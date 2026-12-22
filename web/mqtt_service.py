import os
import threading
import time
from datetime import datetime
from pathlib import Path

import paho.mqtt.client as mqtt
import psutil

from web import config, database


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MqttSecurityService:
    """Manages the local MQTT client, live device state, and SQLite event logging."""

    def __init__(self, on_notify_callback=None):
        self._lock = threading.RLock()
        self._cmd_cond = threading.Condition(self._lock)
        self._stop_event = threading.Event()
        self._reconnect_trigger = threading.Event()
        self._worker_thread: threading.Thread | None = None

        self._client: mqtt.Client | None = None
        self._on_notify = on_notify_callback

        self._started_at_monotonic = time.monotonic()
        self._started_at_iso = _now_iso()

        # Broker settings
        settings = database.get_settings()
        self._broker = str(settings.get("mqtt_broker", "192.168.1.7"))
        self._port = int(settings.get("mqtt_port", 1883))

        # Live runtime state (never fabricated; starts unknown until real MQTT data arrives)
        self.mqtt_status = "Connecting"  # Connected | Disconnected | Connecting | Error
        self.mqtt_ever_connected = False
        self.mqtt_outage_active = False
        self.mqtt_last_connected_at: str | None = None
        self.mqtt_last_error: str | None = None

        self.esp32_status = "Unknown"  # Unknown | Connected
        self.esp32_last_seen: str | None = None

        self.security_mode = "UNKNOWN"  # UNKNOWN | ARMED | DISARMED
        self.system_detail = "UNKNOWN"  # ONLINE_DISARMED | ARMED | VERIFYING | AI_CONFIRMED | AI_REJECTED | AI_ERROR | AI_TIMEOUT | DISARMED
        self.pir_state = "UNKNOWN"  # UNKNOWN | MOTION | CLEAR
        self.pir_last_changed: str | None = None
        self.alarm_state = "UNKNOWN"  # UNKNOWN | ON | OFF
        self.alarm_last_changed: str | None = None

        self.camera_state = "IDLE"  # IDLE | STANDBY | VERIFYING | ERROR
        self.ai_state = "WAITING"  # WAITING | VERIFYING | PERSON | NO_PERSON | AI_ERROR | AI_TIMEOUT
        self.ai_last_result: str | None = None
        self.ai_last_verified_at: str | None = None
        self.ai_verify_duration_sec: float | None = None
        self._verify_started_monotonic: float | None = None
        self.latest_capture_file: str | None = None

        # Pending command tracking (strict confirmation from ESP32)
        self.pending_command: dict | None = None
        self._last_reset_logged_at: float = 0.0

        # Cached process inspection for ai_mqtt_camera.py
        self._ai_proc_checked_at: float = 0.0
        self._ai_proc_running: bool = False

    def set_notify_callback(self, callback) -> None:
        self._on_notify = callback

    def start(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._connection_supervisor,
            name="mqtt-supervisor",
            daemon=True,
        )
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._reconnect_trigger.set()
        with self._lock:
            client = self._client
            self._client = None
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass
            try:
                client.loop_stop()
            except Exception:
                pass

    def reconfigure(self, broker: str, port: int) -> None:
        """Apply new MQTT broker settings and reconnect asynchronously."""
        with self._lock:
            changed = (broker != self._broker) or (int(port) != self._port)
            self._broker = broker
            self._port = int(port)
            if changed:
                self.mqtt_status = "Connecting"
                self.mqtt_last_error = None
                self.esp32_status = "Unknown"
                self._reconnect_trigger.set()

    def _build_client(self) -> mqtt.Client:
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.MQTT_CLIENT_ID,
            protocol=mqtt.MQTTv311,
        )
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=2, max_delay=30)
        return client

    def _connection_supervisor(self) -> None:
        active_broker = None
        active_port = None

        while not self._stop_event.is_set():
            with self._lock:
                target_broker = self._broker
                target_port = self._port
                need_rebuild = (
                    self._client is None
                    or self._reconnect_trigger.is_set()
                    or target_broker != active_broker
                    or target_port != active_port
                )
                if need_rebuild:
                    old_client = self._client
                    self._client = None
                    self._reconnect_trigger.clear()
                else:
                    old_client = None

            if old_client is not None:
                try:
                    old_client.disconnect()
                except Exception:
                    pass
                try:
                    old_client.loop_stop()
                except Exception:
                    pass

            if need_rebuild:
                active_broker = target_broker
                active_port = target_port
                client = self._build_client()
                try:
                    with self._lock:
                        self.mqtt_status = "Connecting"
                        self.mqtt_last_error = None
                    client.connect(active_broker, active_port, keepalive=60)
                    client.loop_start()
                    with self._lock:
                        self._client = client
                except Exception as exc:
                    with self._lock:
                        self.mqtt_status = "Disconnected"
                        self.mqtt_last_error = str(exc)
                        self.esp32_status = "Unknown"
                    self._stop_event.wait(5.0)
                    continue

            self._reconnect_trigger.wait(timeout=2.0)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            with self._lock:
                self.mqtt_status = "Error"
                self.mqtt_last_error = str(reason_code)
            return

        client.subscribe(
            [
                (config.TOPIC_STATUS, 0),
                (config.TOPIC_PIR, 0),
                (config.TOPIC_ALARM, 0),
                (config.TOPIC_AI_RESULT, 0),
            ]
        )

        with self._lock:
            was_outage = self.mqtt_outage_active
            first_connect = not self.mqtt_ever_connected
            self.mqtt_status = "Connected"
            self.mqtt_ever_connected = True
            self.mqtt_outage_active = False
            self.mqtt_last_connected_at = _now_iso()
            self.mqtt_last_error = None

        if was_outage:
            database.insert_event(
                "MQTT_RECONNECTED",
                f"MQTT reconnected to {self._broker}:{self._port}",
                source="MQTT",
            )
            self._emit_notify("MQTT_RECONNECTED", "MQTT reconnected to broker.")
        elif first_connect:
            database.insert_event(
                "MQTT_CONNECTED",
                f"Web Control connected to MQTT broker {self._broker}:{self._port}",
                source="MQTT",
            )

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        if self._stop_event.is_set():
            return

        should_log = False
        with self._lock:
            self.mqtt_status = "Disconnected"
            self.esp32_status = "Unknown"
            if self.mqtt_ever_connected and not self.mqtt_outage_active:
                self.mqtt_outage_active = True
                should_log = True

        if should_log:
            database.insert_event(
                "MQTT_DISCONNECTED",
                f"MQTT disconnected ({reason_code})",
                source="MQTT",
            )
            self._emit_notify("MQTT_DISCONNECTED", "MQTT connection lost!")

    def _emit_notify(self, event_type: str, message: str, image_path: str | None = None) -> None:
        if self._on_notify is not None:
            try:
                self._on_notify(event_type, message, image_path)
            except Exception:
                pass

    def _find_recent_person_capture(self, max_age_sec: float = 30.0) -> str | None:
        captures_dir = self.get_captures_dir()
        if not captures_dir.exists():
            return None
        now = time.time()
        candidates = []
        try:
            for entry in captures_dir.iterdir():
                if entry.is_file() and entry.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    stat = entry.stat()
                    if (now - stat.st_mtime) <= max_age_sec:
                        candidates.append((stat.st_mtime, entry.name))
        except OSError:
            return None
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    def get_captures_dir(self) -> Path:
        settings = database.get_settings()
        raw = str(settings.get("captures_dir", config.CAPTURES_DIR))
        resolved = Path(raw).resolve()
        # Restrict captures path inside BASE_DIR to prevent arbitrary host directory reads
        base_resolved = config.BASE_DIR.resolve()
        try:
            resolved.relative_to(base_resolved)
            return resolved
        except ValueError:
            return config.CAPTURES_DIR.resolve()

    def _on_message(self, client, userdata, message) -> None:
        topic = message.topic
        payload = message.payload.decode("utf-8", errors="replace").strip().upper()
        now_iso = _now_iso()
        now_mono = time.monotonic()

        with self._cmd_cond:
            # All 4 subscribed topics except AI_RESULT originate from ESP32;
            # AI_RESULT originates from ai_mqtt_camera.py
            if topic in (config.TOPIC_STATUS, config.TOPIC_PIR, config.TOPIC_ALARM):
                self.esp32_status = "Connected"
                self.esp32_last_seen = now_iso

            if topic == config.TOPIC_STATUS:
                self._handle_status_message(payload, now_iso, now_mono)
            elif topic == config.TOPIC_PIR:
                self._handle_pir_message(payload, now_iso)
            elif topic == config.TOPIC_ALARM:
                self._handle_alarm_message(payload, now_iso, now_mono)
            elif topic == config.TOPIC_AI_RESULT:
                self._handle_ai_result_message(payload, now_iso, now_mono)

            self._cmd_cond.notify_all()

    def _confirm_pending_if_matched(self, expected_commands: tuple[str, ...]) -> dict | None:
        pending = self.pending_command
        if (
            pending
            and pending.get("status") == "PENDING"
            and pending.get("command") in expected_commands
        ):
            pending["status"] = "CONFIRMED"
            pending["confirmed_at"] = _now_iso()
            return pending
        return None

    def _handle_status_message(self, payload: str, now_iso: str, now_mono: float) -> None:
        prev_mode = self.security_mode
        prev_detail = self.system_detail
        self.system_detail = payload

        if payload in ("ONLINE_DISARMED", "DISARMED"):
            self.security_mode = "DISARMED"
            self.camera_state = "IDLE"

            confirmed = self._confirm_pending_if_matched(("DISARM", "RESET"))
            src = confirmed["source"] if confirmed else "ESP32"

            if confirmed and confirmed["command"] == "RESET":
                if now_mono - self._last_reset_logged_at > 1.5:
                    self._last_reset_logged_at = now_mono
                    database.insert_event("RESET", "System alarm reset (Disarmed mode).", source=src)
                    self._emit_notify("RESET", "He thong da duoc RESET (che do DISARMED).")
            elif payload == "DISARMED" and (prev_mode != "DISARMED" or confirmed):
                database.insert_event("DISARM", "Security system DISARMED by ESP32.", source=src)
                self._emit_notify("DISARM", "He thong da tat bao ve (DISARMED).")
            elif payload == "ONLINE_DISARMED" and prev_detail != "ONLINE_DISARMED":
                database.insert_event("SYSTEM_START", "ESP32 connected online (DISARMED).", source="ESP32")

        elif payload == "ARMED":
            self.security_mode = "ARMED"
            self.camera_state = "STANDBY"

            confirmed = self._confirm_pending_if_matched(("ARM", "RESET"))
            src = confirmed["source"] if confirmed else "ESP32"

            if confirmed and confirmed["command"] == "RESET":
                if now_mono - self._last_reset_logged_at > 1.5:
                    self._last_reset_logged_at = now_mono
                    database.insert_event("RESET", "System alarm reset (Armed mode preserved).", source=src)
                    self._emit_notify("RESET", "Da RESET bao dong (he thong van dang ARMED).")
            elif prev_mode != "ARMED" or confirmed:
                database.insert_event("ARM", "Security system ARMED by ESP32.", source=src)
                self._emit_notify("ARM", "Che do bao ve da bat (ARMED).")

        elif payload == "VERIFYING":
            self.security_mode = "ARMED"
            self.camera_state = "VERIFYING"
            self.ai_state = "VERIFYING"
            self._verify_started_monotonic = now_mono
            self._confirm_pending_if_matched(("ARM",))
            database.insert_event("AI_VERIFYING", "ESP32 requested AI camera verification.", source="ESP32")

        elif payload == "AI_CONFIRMED":
            self.security_mode = "ARMED"
            self.camera_state = "STANDBY"
            self.ai_state = "PERSON"
            self.ai_last_result = "PERSON"
            self.ai_last_verified_at = now_iso
            if self._verify_started_monotonic is not None:
                self.ai_verify_duration_sec = round(now_mono - self._verify_started_monotonic, 2)
                self._verify_started_monotonic = None

        elif payload == "AI_REJECTED":
            self.security_mode = "ARMED"
            self.camera_state = "IDLE"
            self.ai_state = "NO_PERSON"
            self.ai_last_result = "NO_PERSON"
            self.ai_last_verified_at = now_iso
            if self._verify_started_monotonic is not None:
                self.ai_verify_duration_sec = round(now_mono - self._verify_started_monotonic, 2)
                self._verify_started_monotonic = None

        elif payload == "AI_ERROR":
            self.security_mode = "ARMED"
            self.camera_state = "ERROR"
            self.ai_state = "AI_ERROR"
            self.ai_last_result = "AI_ERROR"
            self.ai_last_verified_at = now_iso
            if self._verify_started_monotonic is not None:
                self.ai_verify_duration_sec = round(now_mono - self._verify_started_monotonic, 2)
                self._verify_started_monotonic = None
            if prev_detail != "AI_ERROR":
                database.insert_event(
                    "AI_ERROR",
                    "ESP32 reported AI camera error.",
                    source="ESP32",
                    ai_result="AI_ERROR",
                )
                self._emit_notify("AI_ERROR", "Canh bao: Camera AI gap loi (AI_ERROR).")

        elif payload == "AI_TIMEOUT":
            self.security_mode = "ARMED"
            self.camera_state = "ERROR"
            self.ai_state = "AI_TIMEOUT"
            self.ai_last_result = "AI_TIMEOUT"
            self.ai_last_verified_at = now_iso
            if self._verify_started_monotonic is not None:
                self.ai_verify_duration_sec = round(now_mono - self._verify_started_monotonic, 2)
                self._verify_started_monotonic = None
            database.insert_event(
                "AI_TIMEOUT",
                "AI verification timed out after 15s without AI response.",
                source="ESP32",
                ai_result="AI_TIMEOUT",
            )
            self._emit_notify("AI_TIMEOUT", "Canh bao: Het thoi gian xac minh AI (AI_TIMEOUT).")

    def _handle_pir_message(self, payload: str, now_iso: str) -> None:
        if payload == "MOTION":
            self.pir_state = "MOTION"
            self.pir_last_changed = now_iso
            database.insert_event("PIR_MOTION", "PIR sensor detected motion.", source="ESP32")
        elif payload == "CLEAR":
            self.pir_state = "CLEAR"
            self.pir_last_changed = now_iso
            database.insert_event("PIR_CLEAR", "PIR sensor cleared.", source="ESP32")

    def _handle_alarm_message(self, payload: str, now_iso: str, now_mono: float) -> None:
        prev_alarm = self.alarm_state
        if payload == "ON":
            self.alarm_state = "ON"
            self.alarm_last_changed = now_iso
            database.insert_event(
                "ALARM_ON",
                "Siren and warning LED activated (Person confirmed).",
                source="ESP32",
                ai_result="PERSON",
            )
            self._emit_notify("ALARM_ON", "BAO DONG KICH HOAT: Phat hien xam nhap!")
        elif payload in ("OFF", "RESET"):
            self.alarm_state = "OFF"
            self.alarm_last_changed = now_iso
            confirmed = self._confirm_pending_if_matched(("RESET",))
            if confirmed and (now_mono - self._last_reset_logged_at > 1.5):
                self._last_reset_logged_at = now_mono
                database.insert_event(
                    "RESET",
                    "Alarm turned OFF by RESET command.",
                    source=confirmed["source"],
                )
            elif prev_alarm == "ON":
                database.insert_event("ALARM_OFF", "Alarm siren & LED turned OFF.", source="ESP32")

    def _handle_ai_result_message(self, payload: str, now_iso: str, now_mono: float) -> None:
        self.ai_last_verified_at = now_iso
        if self._verify_started_monotonic is not None:
            self.ai_verify_duration_sec = round(now_mono - self._verify_started_monotonic, 2)
            self._verify_started_monotonic = None

        if payload == "PERSON":
            self.ai_state = "PERSON"
            self.ai_last_result = "PERSON"
            self.camera_state = "STANDBY"
            capture_name = self._find_recent_person_capture(max_age_sec=30.0)
            if capture_name:
                self.latest_capture_file = capture_name
            database.insert_event(
                "AI_PERSON",
                "YOLOv8n confirmed PERSON during verification.",
                source="AI_CAMERA",
                ai_result="PERSON",
                image_path=capture_name,
            )
            self._emit_notify(
                "AI_PERSON",
                "AI xac nhan CO NGUOI!",
                image_path=str(self.get_captures_dir() / capture_name) if capture_name else None,
            )
        elif payload == "NO_PERSON":
            self.ai_state = "NO_PERSON"
            self.ai_last_result = "NO_PERSON"
            self.camera_state = "IDLE"
            database.insert_event(
                "AI_NO_PERSON",
                "YOLOv8n completed check: NO_PERSON detected.",
                source="AI_CAMERA",
                ai_result="NO_PERSON",
            )
        elif payload == "AI_ERROR":
            self.ai_state = "AI_ERROR"
            self.ai_last_result = "AI_ERROR"
            self.camera_state = "ERROR"
            database.insert_event(
                "AI_ERROR",
                "AI camera verification failed with AI_ERROR.",
                source="AI_CAMERA",
                ai_result="AI_ERROR",
            )

    def send_command(self, command: str, source: str = "WEB", wait_confirm_sec: float = 0.0) -> dict:
        cmd = command.strip().upper()
        if cmd not in config.VALID_COMMANDS:
            return {"ok": False, "error": f"Invalid command: {cmd}"}

        with self._cmd_cond:
            if self.mqtt_status != "Connected" or self._client is None:
                return {"ok": False, "error": "MQTT is not connected. Cannot send command."}

            # Prevent rapid spam while a command is still waiting for ESP32 confirmation
            if (
                self.pending_command
                and self.pending_command.get("status") == "PENDING"
                and (time.monotonic() - self.pending_command["requested_mono"]) < 2.0
            ):
                return {
                    "ok": False,
                    "error": f"Command {self.pending_command['command']} is currently awaiting ESP32 confirmation.",
                }

            info = self._client.publish(config.TOPIC_CMD, cmd, qos=0, retain=False)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                return {"ok": False, "error": f"MQTT publish failed (code {info.rc})."}

            pending = {
                "command": cmd,
                "source": source.upper(),
                "status": "PENDING",
                "requested_at": _now_iso(),
                "requested_mono": time.monotonic(),
                "confirmed_at": None,
            }
            self.pending_command = pending

            if wait_confirm_sec > 0:
                deadline = time.monotonic() + wait_confirm_sec
                while pending["status"] == "PENDING":
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        pending["status"] = "TIMEOUT"
                        break
                    self._cmd_cond.wait(timeout=remaining)

            return {
                "ok": True,
                "command": cmd,
                "status": pending["status"],
                "requested_at": pending["requested_at"],
                "confirmed_at": pending["confirmed_at"],
                "security_mode": self.security_mode,
                "alarm_state": self.alarm_state,
            }

    def is_ai_process_running(self) -> bool:
        now = time.monotonic()
        if (now - self._ai_proc_checked_at) < 3.0:
            return self._ai_proc_running

        running = False
        try:
            for proc in psutil.process_iter(["name", "cmdline"]):
                name = (proc.info.get("name") or "").lower()
                if "python" not in name:
                    continue
                cmdline = " ".join(proc.info.get("cmdline") or []).lower()
                if config.AI_SCRIPT_NAME.lower() in cmdline:
                    running = True
                    break
        except Exception:
            running = False

        self._ai_proc_running = running
        self._ai_proc_checked_at = now
        return running

    def get_latest_capture_info(self) -> dict | None:
        captures_dir = self.get_captures_dir()
        if not captures_dir.exists():
            return None
        latest_entry = None
        latest_mtime = -1.0
        try:
            for entry in captures_dir.iterdir():
                if entry.is_file() and entry.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    mtime = entry.stat().st_mtime
                    if mtime > latest_mtime:
                        latest_mtime = mtime
                        latest_entry = entry
        except OSError:
            return None

        if latest_entry is None:
            return None

        stat = latest_entry.stat()
        return {
            "filename": latest_entry.name,
            "url": f"/api/captures/{latest_entry.name}",
            "captured_at": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            "size_kb": round(stat.st_size / 1024, 1),
        }

    def list_recent_captures(self, limit: int = 12) -> list[dict]:
        captures_dir = self.get_captures_dir()
        if not captures_dir.exists():
            return []
        entries = []
        try:
            for entry in captures_dir.iterdir():
                if entry.is_file() and entry.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    stat = entry.stat()
                    entries.append(
                        {
                            "filename": entry.name,
                            "url": f"/api/captures/{entry.name}",
                            "captured_at": datetime.fromtimestamp(stat.st_mtime)
                            .astimezone()
                            .isoformat(timespec="seconds"),
                            "size_kb": round(stat.st_size / 1024, 1),
                            "_mtime": stat.st_mtime,
                        }
                    )
        except OSError:
            return []

        entries.sort(key=lambda item: item["_mtime"], reverse=True)
        for item in entries:
            item.pop("_mtime", None)
        return entries[:limit]

    def get_snapshot(self, telegram_status: str = "Unknown") -> dict:
        ai_running = self.is_ai_process_running()
        latest_capture = self.get_latest_capture_info()

        with self._lock:
            pending = dict(self.pending_command) if self.pending_command else None
            if (
                pending
                and pending.get("status") == "PENDING"
                and (time.monotonic() - pending.get("requested_mono", 0)) > 6.0
            ):
                pending["status"] = "TIMEOUT"
                self.pending_command["status"] = "TIMEOUT"

            if pending:
                pending.pop("requested_mono", None)

            uptime_seconds = int(time.monotonic() - self._started_at_monotonic)

            return {
                "server_time": _now_iso(),
                "started_at": self._started_at_iso,
                "uptime_seconds": uptime_seconds,
                "mqtt": {
                    "status": self.mqtt_status,
                    "broker": self._broker,
                    "port": self._port,
                    "client_id": config.MQTT_CLIENT_ID,
                    "last_connected_at": self.mqtt_last_connected_at,
                    "last_error": self.mqtt_last_error,
                },
                "esp32": {
                    "status": self.esp32_status,
                    "last_seen": self.esp32_last_seen,
                    "heartbeat_supported": False,
                },
                "system": {
                    "security_mode": self.security_mode,
                    "detail": self.system_detail,
                    "pir": self.pir_state,
                    "pir_last_changed": self.pir_last_changed,
                    "alarm": self.alarm_state,
                    "alarm_last_changed": self.alarm_last_changed,
                    "camera": self.camera_state,
                    "ai_state": self.ai_state,
                    "ai_last_result": self.ai_last_result,
                    "ai_last_verified_at": self.ai_last_verified_at,
                    "ai_verify_duration_sec": self.ai_verify_duration_sec,
                    "ai_process_running": ai_running,
                    "yolo_model_exists": config.YOLO_MODEL_PATH.exists(),
                    "telegram_status": telegram_status,
                },
                "pending_command": pending,
                "latest_capture": latest_capture,
            }
