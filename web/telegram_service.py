import queue
import threading
import time
from datetime import datetime

import requests

from web import config


class TelegramSecurityService:
    """Bot Telegram chay polling: nhan lenh /arm, /disarm, /reset, /status va gui canh bao."""

    def __init__(self, mqtt_service):
        self._mqtt = mqtt_service
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._send_thread: threading.Thread | None = None
        self._send_queue: queue.Queue = queue.Queue(maxsize=40)

        token, chat_ids = config.get_telegram_credentials()
        self._token = token
        self._authorized_chat_ids = set(chat_ids)

        self._status = "Connected" if config.is_telegram_configured() else "Not Configured"
        self._bot_username: str | None = None
        self._last_error: str | None = None

        self._last_notified_event: tuple[str, str] | None = None
        self._last_notified_mono: float = 0.0

    def start(self) -> None:
        if not (self._token and self._authorized_chat_ids):
            with self._lock:
                self._status = "Not Configured"
                self._last_error = "Thieu TELEGRAM_BOT_TOKEN hoac TELEGRAM_CHAT_ID trong .env"
            return

        if self._poll_thread and self._poll_thread.is_alive():
            return

        self._stop_event.clear()
        self._send_thread = threading.Thread(
            target=self._send_worker,
            name="telegram-sender",
            daemon=True,
        )
        self._poll_thread = threading.Thread(
            target=self._poll_worker,
            name="telegram-poller",
            daemon=True,
        )
        self._send_thread.start()
        self._poll_thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def get_status_label(self) -> str:
        with self._lock:
            return self._status

    def enqueue_text(self, chat_id: str, text: str) -> None:
        if not self._token or not chat_id:
            return
        try:
            self._send_queue.put_nowait(("text", str(chat_id), text))
        except queue.Full:
            pass

    def enqueue_photo(self, chat_id: str, image_path: str, caption: str) -> None:
        if not self._token or not chat_id or not image_path:
            return
        try:
            self._send_queue.put_nowait(("photo", str(chat_id), image_path, caption))
        except queue.Full:
            pass

    def notify_event(self, event_type: str, message: str, image_path: str | None = None) -> None:
        """Gui canh bao Telegram (tranh gui trung voi ai_mqtt_camera.py khi camera dang chay)."""
        if not (self._token and self._authorized_chat_ids):
            return

        ai_handled_events = {
            "ARM",
            "DISARM",
            "AI_PERSON",
            "AI_ERROR",
            "AI_TIMEOUT",
            "MQTT_DISCONNECTED",
            "MQTT_RECONNECTED",
        }
        if event_type in ai_handled_events and self._mqtt.is_ai_process_running():
            return

        now_mono = time.monotonic()
        dedup_key = (event_type, message)
        with self._lock:
            if (
                self._last_notified_event == dedup_key
                and (now_mono - self._last_notified_mono) < 5.0
            ):
                return
            self._last_notified_event = dedup_key
            self._last_notified_mono = now_mono

        ts_str = datetime.now().astimezone().strftime("%d/%m/%Y %H:%M:%S")
        snapshot = self._mqtt.get_snapshot(self.get_status_label())
        sys_state = snapshot["system"]
        full_text = (
            f"SMART AI SECURITY\n"
            f"{message}\n"
            f"Thoi gian: {ts_str}\n"
            f"Che do: {sys_state['security_mode']} | Bao dong: {sys_state['alarm']}"
        )

        for chat_id in self._authorized_chat_ids:
            if image_path and event_type == "AI_PERSON":
                self.enqueue_photo(chat_id, image_path, full_text)
            else:
                self.enqueue_text(chat_id, full_text)

    def _api_url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self._token}/{method}"

    def _send_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = self._send_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                kind = job[0]
                if kind == "text":
                    _, chat_id, text = job
                    resp = requests.post(
                        self._api_url("sendMessage"),
                        data={"chat_id": chat_id, "text": text},
                        timeout=15,
                    )
                elif kind == "photo":
                    _, chat_id, image_path, caption = job
                    with open(image_path, "rb") as photo_file:
                        resp = requests.post(
                            self._api_url("sendPhoto"),
                            data={"chat_id": chat_id, "caption": caption},
                            files={"photo": photo_file},
                            timeout=30,
                        )
                else:
                    continue

                resp.raise_for_status()
                payload = resp.json()
                if not payload.get("ok"):
                    with self._lock:
                        self._last_error = str(payload.get("description") or "Telegram API error")
            except Exception as exc:
                with self._lock:
                    self._last_error = str(exc)
            finally:
                self._send_queue.task_done()

    def _verify_bot(self) -> bool:
        try:
            resp = requests.get(self._api_url("getMe"), timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if data.get("ok"):
                result = data.get("result") or {}
                with self._lock:
                    self._status = "Connected"
                    self._bot_username = result.get("username")
                    self._last_error = None
                return True
            with self._lock:
                self._status = "Error"
                self._last_error = str(data.get("description") or "getMe failed")
            return False
        except Exception as exc:
            with self._lock:
                self._status = "Disconnected"
                self._last_error = str(exc)
            return False

    def _drain_old_updates(self) -> int | None:
        """Bo qua tin nhan cu ton dong truoc khi web khoi dong de tranh chay nham lenh cu."""
        try:
            resp = requests.get(
                self._api_url("getUpdates"),
                params={"offset": -1, "timeout": 0},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("ok") and data.get("result"):
                return int(data["result"][-1]["update_id"]) + 1
        except Exception:
            pass
        return None

    def _poll_worker(self) -> None:
        offset: int | None = None
        verified_once = False

        while not self._stop_event.is_set():
            if not verified_once:
                if not self._verify_bot():
                    self._stop_event.wait(10.0)
                    continue
                verified_once = True
                offset = self._drain_old_updates()

            try:
                params = {"timeout": 20, "allowed_updates": '["message"]'}
                if offset is not None:
                    params["offset"] = offset

                resp = requests.get(
                    self._api_url("getUpdates"),
                    params=params,
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()

                if not data.get("ok"):
                    with self._lock:
                        self._status = "Error"
                        self._last_error = str(data.get("description") or "getUpdates failed")
                    self._stop_event.wait(5.0)
                    continue

                with self._lock:
                    self._status = "Connected"
                    self._last_error = None

                for update in data.get("result") or []:
                    offset = int(update["update_id"]) + 1
                    msg = update.get("message")
                    if msg:
                        self._handle_incoming_message(msg)

            except requests.RequestException as exc:
                with self._lock:
                    self._status = "Disconnected"
                    self._last_error = str(exc)
                self._stop_event.wait(8.0)
            except Exception as exc:
                with self._lock:
                    self._status = "Error"
                    self._last_error = str(exc)
                self._stop_event.wait(5.0)

    def _handle_incoming_message(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "").strip()
        text = (msg.get("text") or "").strip()

        if not chat_id or not text:
            return

        # Kiem tra Chat ID hop le: chan nguoi la gui lenh bat/tat he thong
        if chat_id not in self._authorized_chat_ids:
            self._mqtt.record_event(
                "TELEGRAM_DENIED",
                f"Tu choi lenh Telegram tu Chat ID la: {chat_id}",
                source="TELEGRAM",
            )
            self.enqueue_text(
                chat_id,
                "SMART AI SECURITY\nTruy cap bi tu choi! Tai khoan nay khong co quyen dieu khien.",
            )
            return

        cmd = text.split()[0].split("@")[0].lower()

        if cmd == "/start":
            self._mqtt.record_event("TELEGRAM_CMD", "Da chay lenh /start", source="TELEGRAM")
            self.enqueue_text(
                chat_id,
                "SMART AI SECURITY - BOT DIEU KHIEN\n\n"
                "/arm - Bat che do bao ve\n"
                "/disarm - Tat che do bao ve\n"
                "/reset - Tat bao dong (giu che do hien tai)\n"
                "/status - Xem trang thai he thong",
            )

        elif cmd == "/status":
            self._mqtt.record_event("TELEGRAM_CMD", "Da kiem tra /status", source="TELEGRAM")
            snap = self._mqtt.get_snapshot(self.get_status_label())
            sys_info = snap["system"]
            mqtt_info = snap["mqtt"]
            esp_info = snap["esp32"]
            ts_str = datetime.now().astimezone().strftime("%d/%m/%Y %H:%M:%S")
            self.enqueue_text(
                chat_id,
                "SMART AI SECURITY - TRANG THAI\n\n"
                f"Thoi gian: {ts_str}\n"
                f"Che do bao ve: {sys_info['security_mode']} ({sys_info['detail']})\n"
                f"ESP32: {esp_info['status']}\n"
                f"MQTT Broker: {mqtt_info['status']}\n"
                f"Cam bien PIR: {sys_info['pir']}\n"
                f"Bao dong: {sys_info['alarm']}\n"
                f"AI Camera: {'Online' if sys_info['ai_process_running'] else 'Offline'} ({sys_info['camera']})\n"
                f"Ket qua AI gan nhat: {sys_info['ai_last_result'] or 'Chua co'}",
            )

        elif cmd in ("/arm", "/disarm", "/reset"):
            mqtt_cmd = cmd[1:].upper()
            self._mqtt.record_event("TELEGRAM_CMD", f"Nhan lenh {cmd} tu Telegram", source="TELEGRAM")
            result = self._mqtt.send_command(mqtt_cmd, source="TELEGRAM", wait_confirm_sec=6.0)

            if not result["ok"]:
                self.enqueue_text(chat_id, f"SMART AI SECURITY\nLoi gui lenh {mqtt_cmd}: {result['error']}")
                return

            if result["status"] == "CONFIRMED":
                self.enqueue_text(
                    chat_id,
                    f"SMART AI SECURITY\n"
                    f"ESP32 da xac nhan lenh {mqtt_cmd}!\n"
                    f"Che do: {result['security_mode']} | Bao dong: {result['alarm_state']}",
                )
            else:
                self.enqueue_text(
                    chat_id,
                    f"SMART AI SECURITY\n"
                    f"Da gui {mqtt_cmd} nhung ESP32 chua phan hoi (Timeout).",
                )
        else:
            self.enqueue_text(chat_id, "Lenh khong hop le. Dung /start de xem danh sach lenh.")
