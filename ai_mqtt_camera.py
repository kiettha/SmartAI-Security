import os
import cv2
import time
import queue
import threading
import requests

from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

import paho.mqtt.client as mqtt
from ultralytics import YOLO


# ==================================================
# 1. CAU HINH HE THONG (DOC TU .env)
# ==================================================

load_dotenv()

BROKER = os.getenv("MQTT_BROKER", "192.168.1.6").strip()
PORT = int(os.getenv("MQTT_PORT", "1883"))

# Client ID rieng biet cho worker camera AI, khong duoc trung voi Web hay ESP32
CLIENT_ID = "smartai_camera_ai_01"

TOPIC_STATUS = "smartsecurity/device/status"
TOPIC_PIR = "smartsecurity/device/pir"
TOPIC_AI_RESULT = "smartsecurity/ai/result"

MODEL_PATH = "yolov8n.pt"
CAPTURES_DIR = Path("captures")

CAMERA_ID = int(os.getenv("CAMERA_INDEX", "0"))
CONFIDENCE = float(os.getenv("YOLO_CONFIDENCE", "0.45"))
IMAGE_SIZE = 416

# Thoi gian mo camera kiem tra moi lan PIR kich hoat (giay)
VERIFY_SECONDS = int(os.getenv("AI_VERIFY_SECONDS", "10"))
# Phai nhan dien du 5 frame co nguoi moi chot bao dong de giam bao gia
PERSON_HITS_REQUIRED = 5
# Giu toi da 100 anh moi nhat trong captures/ de tranh day o dia
MAX_CAPTURES = int(os.getenv("MAX_CAPTURES", "100"))
# Cho phep tat cua so hien thi camera neu chay ngam (SHOW_CAMERA_PREVIEW=false)
SHOW_PREVIEW = os.getenv("SHOW_CAMERA_PREVIEW", "true").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TELEGRAM_ENABLED = bool(TELEGRAM_TOKEN and TELEGRAM_CHAT_ID)

CAPTURES_DIR.mkdir(parents=True, exist_ok=True)


# ==================================================
# 2. TRANG THAI TOAN CUC & HANG DOI
# ==================================================

armed_state = False

state_lock = threading.Lock()
mqtt_lock = threading.Lock()

shutdown_event = threading.Event()
connected_event = threading.Event()
# Co bao dang kiem tra camera: tranh mo nhieu luong camera cung luc neu PIR kich lien tuc
verification_active = threading.Event()

# Hang doi kich thuoc 1: chi giu yeu cau PIR moi nhat khi dang ranh
motion_queue = queue.Queue(maxsize=1)
# Hang doi rieng cho Telegram de viec gui anh qua mang khong lam cham luong YOLO
telegram_queue = queue.Queue(maxsize=30)

mqtt_outage_active = False
mqtt_ever_connected = False


def is_armed() -> bool:
    with state_lock:
        return armed_state


def cleanup_old_captures(max_files: int = MAX_CAPTURES) -> None:
    """Xoa bot anh cu trong captures/ neu vuot qua so luong cho phep."""
    if max_files <= 0 or not CAPTURES_DIR.exists():
        return
    try:
        files = [
            p
            for p in CAPTURES_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png")
        ]
        if len(files) <= max_files:
            return
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old_file in files[max_files:]:
            try:
                old_file.unlink()
            except OSError:
                pass
    except OSError:
        pass


# ==================================================
# 3. GUI THONG BAO TELEGRAM (CHAY THREAD RIENG)
# ==================================================


def notify_text(message: str) -> None:
    if not TELEGRAM_ENABLED:
        print("TELEGRAM NOT CONFIGURED")
        return
    try:
        telegram_queue.put_nowait(("text", message))
    except queue.Full:
        print("TELEGRAM QUEUE FULL")


def notify_photo(path: str, caption: str) -> None:
    if not TELEGRAM_ENABLED:
        return
    try:
        telegram_queue.put_nowait(("photo", path, caption))
    except queue.Full:
        print("TELEGRAM QUEUE FULL")


def _send_telegram_to_chat(chat_id: str, job: tuple) -> None:
    kind = job[0]
    if kind == "text":
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        resp = requests.post(
            url,
            data={"chat_id": chat_id, "text": job[1]},
            timeout=15,
        )
    elif kind == "photo":
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
        with open(job[1], "rb") as photo:
            resp = requests.post(
                url,
                data={"chat_id": chat_id, "caption": job[2]},
                files={"photo": photo},
                timeout=30,
            )
    else:
        return

    resp.raise_for_status()
    result = resp.json()
    if result.get("ok"):
        print("TELEGRAM SENT OK")
    else:
        print("TELEGRAM API ERROR:", result)


def telegram_worker() -> None:
    """Thread nen gui tin nhan/anh Telegram doc lap voi vong lap camera."""
    print("TELEGRAM WORKER STARTED")
    chat_ids = [cid.strip() for cid in (TELEGRAM_CHAT_ID or "").split(",") if cid.strip()]

    while not shutdown_event.is_set():
        try:
            job = telegram_queue.get(timeout=1)
        except queue.Empty:
            continue

        try:
            for cid in chat_ids:
                _send_telegram_to_chat(cid, job)
        except Exception as error:
            print("TELEGRAM ERROR:", error)
        finally:
            telegram_queue.task_done()


# ==================================================
# 4. MQTT CALLBACKS
# ==================================================


def on_connect(client, userdata, flags, reason_code, properties):
    global mqtt_outage_active, mqtt_ever_connected

    if reason_code.is_failure:
        print("MQTT CONNECTION FAILED:", reason_code)
        return

    print("MQTT CONNECTED")
    with mqtt_lock:
        was_disconnected = mqtt_outage_active
        mqtt_outage_active = False
        mqtt_ever_connected = True

    connected_event.set()
    client.subscribe([(TOPIC_STATUS, 0), (TOPIC_PIR, 0)])
    print("MQTT SUBSCRIPTIONS READY")

    if was_disconnected:
        notify_text("SMART AI SECURITY\nMQTT DA KET NOI TRO LAI!")


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    global mqtt_outage_active

    connected_event.clear()
    print("MQTT DISCONNECTED:", reason_code)
    if shutdown_event.is_set():
        return

    with mqtt_lock:
        should_notify = mqtt_ever_connected and not mqtt_outage_active
        if should_notify:
            mqtt_outage_active = True

    if should_notify:
        notify_text(
            "SMART AI SECURITY\n"
            "CANH BAO: MAT KET NOI MQTT!\n"
            "He thong dang thu ket noi lai."
        )


def on_message(client, userdata, message):
    global armed_state

    topic = message.topic
    payload = message.payload.decode("utf-8", errors="replace").strip().upper()
    print("MQTT:", topic, "=>", payload)

    if topic == TOPIC_STATUS:
        with state_lock:
            previous_state = armed_state
            if payload in ("ONLINE_DISARMED", "DISARMED"):
                armed_state = False
            elif payload in (
                "ARMED",
                "VERIFYING",
                "AI_CONFIRMED",
                "AI_REJECTED",
                "AI_ERROR",
                "AI_TIMEOUT",
            ):
                armed_state = True
            current_state = armed_state

        if payload == "ARMED" and not previous_state and current_state:
            notify_text("SMART AI SECURITY\nSYSTEM ARMED\nChe do bao ve da bat.")
        elif payload == "DISARMED" and previous_state:
            notify_text("SMART AI SECURITY\nSYSTEM DISARMED\nChe do bao ve da tat.")
        elif payload in ("AI_ERROR", "AI_TIMEOUT"):
            notify_text(
                "SMART AI SECURITY\n"
                "CANH BAO: AI KHONG XAC MINH DUOC!\n"
                f"Trang thai: {payload}"
            )

    elif topic == TOPIC_PIR:
        if payload == "MOTION" and is_armed():
            if verification_active.is_set():
                print("VERIFICATION ALREADY RUNNING")
                return
            try:
                motion_queue.put_nowait(time.monotonic())
                print("AI VERIFICATION QUEUED")
            except queue.Full:
                print("AI REQUEST ALREADY QUEUED")


# ==================================================
# 5. GUI KET QUA AI QUA MQTT
# ==================================================


def publish_ai_result(client, result: str) -> bool:
    if not is_armed():
        return False
    if not connected_event.is_set():
        print("MQTT NOT CONNECTED")
        return False

    info = client.publish(TOPIC_AI_RESULT, result, qos=0, retain=False)
    if info.rc == mqtt.MQTT_ERR_SUCCESS:
        print("AI RESULT SENT:", result)
        return True

    print("AI PUBLISH FAILED:", info.rc)
    return False


def send_person_telegram_alert(snapshot_path: str | None) -> None:
    timestamp = datetime.now().astimezone().strftime("%d/%m/%Y %H:%M:%S")
    caption = (
        "SMART AI SECURITY\n\n"
        "CANH BAO PHAT HIEN NGUOI!\n\n"
        f"Thoi gian: {timestamp}\n"
        "PIR: MOTION\n"
        "AI: PERSON\n"
        "He thong: ARMED\n"
        "Ket qua: XAC NHAN CO NGUOI"
    )
    if snapshot_path:
        notify_photo(snapshot_path, caption)
    else:
        notify_text(caption)


# ==================================================
# 6. MO CAMERA & NHAN DIEN NGUOI BANG YOLOv8n
# ==================================================


def verify_camera(client, model) -> None:
    """
    Mo camera toi da VERIFY_SECONDS (10s) khi co PIR (khong giu camera 24/24).
    Ngay khi du PERSON_HITS_REQUIRED (5 frame) la chot PERSON, gui bao dong MQTT + Telegram ngay,
    nhung van giu camera chay tiep cho het 10 giay de tiep tuc quan sat.
    """
    print("\n================================")
    print("STARTING CAMERA VERIFICATION")
    print("================================")

    if not is_armed():
        return

    cap = cv2.VideoCapture(CAMERA_ID, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(CAMERA_ID)

    if not cap.isOpened():
        print("CAMERA ERROR")
        cap.release()
        publish_ai_result(client, "AI_ERROR")
        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass

    start_time = time.monotonic()
    person_hits = 0
    frames_read = 0
    final_result = "NO_PERSON"
    snapshot_path = None
    result_published = False

    try:
        while (time.monotonic() - start_time) < VERIFY_SECONDS:
            if not is_armed():
                print("SYSTEM DISARMED - CANCEL")
                if not result_published:
                    final_result = None
                break

            ret, frame = cap.read()
            if not ret:
                print("CAMERA FRAME ERROR")
                if not result_published:
                    final_result = "AI_ERROR"
                break

            frames_read += 1

            # classes=[0] chi nhan dien lop 'person' trong tap COCO de tang toc CPU
            results = model.predict(
                source=frame,
                imgsz=IMAGE_SIZE,
                conf=CONFIDENCE,
                classes=[0],
                device="cpu",
                verbose=False,
            )

            result = results[0]
            person_detected = result.boxes is not None and len(result.boxes) > 0
            if person_detected:
                person_hits += 1

            annotated = result.plot()

            # Du 5 frame co nguoi -> chup anh, gui MQTT + Telegram NGAY, nhung cam van chay tiep het 10s
            if person_hits >= PERSON_HITS_REQUIRED and not result_published:
                timestamp_file = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                snapshot_path = str(CAPTURES_DIR / f"person_{timestamp_file}.jpg")
                saved = cv2.imwrite(snapshot_path, annotated)
                if not saved:
                    snapshot_path = None
                else:
                    cleanup_old_captures(MAX_CAPTURES)

                final_result = "PERSON"
                print("PERSON CONFIRMED! Sending immediate alert while camera keeps running...")

                if publish_ai_result(client, "PERSON"):
                    result_published = True
                    send_person_telegram_alert(snapshot_path)

            if SHOW_PREVIEW:
                elapsed = time.monotonic() - start_time
                status_text = "CONFIRMED - ALERT SENT" if result_published else f"HITS: {person_hits}/{PERSON_HITS_REQUIRED}"
                cv2.putText(
                    annotated,
                    "SMART AI SECURITY",
                    (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 255),
                    2,
                )
                cv2.putText(
                    annotated,
                    status_text,
                    (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 0, 255) if result_published else (0, 255, 0),
                    2,
                )
                cv2.putText(
                    annotated,
                    f"TIME: {elapsed:.1f}s / {VERIFY_SECONDS}s",
                    (10, 90),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 0),
                    2,
                )
                cv2.imshow("SMART AI SECURITY", annotated)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    print("MANUAL CAMERA CANCEL")
                    if not result_published:
                        final_result = "AI_ERROR"
                    break

        if frames_read == 0 and not result_published:
            final_result = "AI_ERROR"

    except Exception as error:
        print("YOLO ERROR:", error)
        if not result_published:
            final_result = "AI_ERROR"
    finally:
        cap.release()
        if SHOW_PREVIEW:
            cv2.destroyAllWindows()

    print("CAMERA CLOSED")

    # Chi gui ket qua luc dong camera neu chua gui PERSON truoc do
    if final_result is not None and not result_published:
        publish_ai_result(client, final_result)

    print("VERIFICATION RESULT:", final_result)


# ==================================================
# 7. CHUONG TRINH CHINH
# ==================================================


def main():
    loop_started = False

    if TELEGRAM_ENABLED:
        threading.Thread(target=telegram_worker, daemon=True).start()
        print("TELEGRAM READY")
    else:
        print("TELEGRAM NOT CONFIGURED")

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
        protocol=mqtt.MQTTv311,
    )
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=2, max_delay=30)

    try:
        print(f"CONNECTING MQTT ({BROKER}:{PORT})...")
        while not shutdown_event.is_set():
            try:
                client.connect(BROKER, PORT, keepalive=60)
                break
            except Exception as error:
                print("MQTT INITIAL CONNECTION ERROR:", error)
                time.sleep(5)

        if shutdown_event.is_set():
            return

        client.loop_start()
        loop_started = True

        if not connected_event.wait(timeout=15):
            raise RuntimeError("MQTT CONNECTION TIMEOUT")

        print("\nLOADING YOLO MODEL...")
        model = YOLO(MODEL_PATH)
        print("YOLO READY!")

        if TELEGRAM_ENABLED:
            notify_text(
                "SMART AI SECURITY\n"
                "AI CAMERA SYSTEM ONLINE\n"
                "Dang cho su kien PIR."
            )

        print("\n================================")
        print("SMART AI SECURITY READY")
        print("WAITING FOR PIR EVENT...")
        print("================================")

        while not shutdown_event.is_set():
            try:
                event_time = motion_queue.get(timeout=1)
            except queue.Empty:
                continue

            if time.monotonic() - event_time > 10:
                print("OLD EVENT IGNORED")
                continue
            if not is_armed():
                print("SYSTEM DISARMED - IGNORED")
                continue
            if not connected_event.is_set():
                print("MQTT OFFLINE - IGNORE EVENT")
                continue
            if verification_active.is_set():
                continue

            verification_active.set()
            try:
                verify_camera(client, model)
            finally:
                verification_active.clear()

    except KeyboardInterrupt:
        print("\nSTOPPING AI SYSTEM...")
    except Exception as error:
        print("SYSTEM ERROR:", error)
    finally:
        shutdown_event.set()
        if loop_started:
            client.disconnect()
            client.loop_stop()
        if SHOW_PREVIEW:
            cv2.destroyAllWindows()
        print("AI SYSTEM STOPPED")


if __name__ == "__main__":
    main()
