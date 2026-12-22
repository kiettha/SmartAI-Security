
import os
import cv2
import time
import queue
import threading
import requests

from datetime import datetime
from dotenv import load_dotenv

import paho.mqtt.client as mqtt
from ultralytics import YOLO


# ==================================================
# 1. CONFIGURATION
# ==================================================

load_dotenv()

BROKER = "192.168.1.7"
PORT = 1883

# Chi mot chuong trinh duoc phep dung Client ID nay
CLIENT_ID = "smartai_camera_ai_01"

TOPIC_STATUS = "smartsecurity/device/status"
TOPIC_PIR = "smartsecurity/device/pir"
TOPIC_AI_RESULT = "smartsecurity/ai/result"

MODEL_PATH = "yolov8n.pt"

CAMERA_ID = 0

CONFIDENCE = 0.45
IMAGE_SIZE = 416

VERIFY_SECONDS = 10
PERSON_HITS_REQUIRED = 5

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

TELEGRAM_ENABLED = bool(
    TELEGRAM_TOKEN and TELEGRAM_CHAT_ID
)

os.makedirs("captures", exist_ok=True)


# ==================================================
# 2. GLOBAL STATE
# ==================================================

armed_state = False

state_lock = threading.Lock()
mqtt_lock = threading.Lock()

shutdown_event = threading.Event()
connected_event = threading.Event()
verification_active = threading.Event()

motion_queue = queue.Queue(maxsize=1)
telegram_queue = queue.Queue(maxsize=30)

# Chong gui lap thong bao MQTT
mqtt_outage_active = False
mqtt_ever_connected = False


def is_armed():

    with state_lock:
        return armed_state


# ==================================================
# 3. TELEGRAM NOTIFICATION
# ==================================================

def notify_text(message):

    if not TELEGRAM_ENABLED:
        print("TELEGRAM NOT CONFIGURED")
        return

    try:

        telegram_queue.put_nowait(
            ("text", message)
        )

    except queue.Full:

        print("TELEGRAM QUEUE FULL")


def notify_photo(path, caption):

    if not TELEGRAM_ENABLED:
        return

    try:

        telegram_queue.put_nowait(
            ("photo", path, caption)
        )

    except queue.Full:

        print("TELEGRAM QUEUE FULL")


def telegram_worker():

    print("TELEGRAM WORKER STARTED")

    while not shutdown_event.is_set():

        try:

            job = telegram_queue.get(timeout=1)

        except queue.Empty:

            continue

        try:

            if job[0] == "text":

                url = (
                    f"https://api.telegram.org/"
                    f"bot{TELEGRAM_TOKEN}/sendMessage"
                )

                response = requests.post(
                    url,
                    data={
                        "chat_id": TELEGRAM_CHAT_ID,
                        "text": job[1]
                    },
                    timeout=15
                )

            elif job[0] == "photo":

                url = (
                    f"https://api.telegram.org/"
                    f"bot{TELEGRAM_TOKEN}/sendPhoto"
                )

                with open(job[1], "rb") as photo:

                    response = requests.post(
                        url,
                        data={
                            "chat_id": TELEGRAM_CHAT_ID,
                            "caption": job[2]
                        },
                        files={
                            "photo": photo
                        },
                        timeout=30
                    )

            response.raise_for_status()

            result = response.json()

            if result.get("ok"):

                print("TELEGRAM SENT OK")

            else:

                print("TELEGRAM API ERROR:", result)

        except Exception as error:

            print("TELEGRAM ERROR:", error)

        finally:

            telegram_queue.task_done()


# ==================================================
# 4. MQTT CONNECTION CALLBACKS
# ==================================================

def on_connect(
    client,
    userdata,
    flags,
    reason_code,
    properties
):

    global mqtt_outage_active
    global mqtt_ever_connected

    if reason_code.is_failure:

        print("MQTT CONNECTION FAILED:", reason_code)
        return

    print("MQTT CONNECTED")

    with mqtt_lock:

        was_disconnected = mqtt_outage_active
        mqtt_outage_active = False
        mqtt_ever_connected = True

    connected_event.set()

    client.subscribe([
        (TOPIC_STATUS, 0),
        (TOPIC_PIR, 0)
    ])

    print("MQTT SUBSCRIPTIONS READY")

    # Chi thong bao khi da tung ket noi va bi mat ket noi
    if was_disconnected:

        notify_text(
            "SMART AI SECURITY\n"
            "MQTT DA KET NOI TRO LAI!"
        )


def on_disconnect(
    client,
    userdata,
    disconnect_flags,
    reason_code,
    properties
):

    global mqtt_outage_active

    connected_event.clear()

    print("MQTT DISCONNECTED:", reason_code)

    if shutdown_event.is_set():
        return

    with mqtt_lock:

        should_notify = (
            mqtt_ever_connected
            and not mqtt_outage_active
        )

        if should_notify:
            mqtt_outage_active = True

    # Moi su co chi thong bao mot lan
    if should_notify:

        notify_text(
            "SMART AI SECURITY\n"
            "CANH BAO: MAT KET NOI MQTT!\n"
            "He thong dang thu ket noi lai."
        )


# ==================================================
# 5. MQTT MESSAGE CALLBACK
# ==================================================

def on_message(client, userdata, message):

    global armed_state

    topic = message.topic

    payload = message.payload.decode(
        "utf-8"
    ).strip().upper()

    print("MQTT:", topic, "=>", payload)

    if topic == TOPIC_STATUS:

        with state_lock:

            previous_state = armed_state

            if payload in (
                "ONLINE_DISARMED",
                "DISARMED"
            ):

                armed_state = False

            elif payload in (
                "ARMED",
                "VERIFYING",
                "AI_CONFIRMED",
                "AI_REJECTED",
                "AI_ERROR",
                "AI_TIMEOUT"
            ):

                armed_state = True

            current_state = armed_state

        # ARM notification
        if (
            payload == "ARMED"
            and not previous_state
            and current_state
        ):

            notify_text(
                "SMART AI SECURITY\n"
                "SYSTEM ARMED\n"
                "Che do bao ve da bat."
            )

        # DISARM notification
        elif (
            payload == "DISARMED"
            and previous_state
        ):

            notify_text(
                "SMART AI SECURITY\n"
                "SYSTEM DISARMED\n"
                "Che do bao ve da tat."
            )

        # AI errors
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

                motion_queue.put_nowait(
                    time.monotonic()
                )

                print("AI VERIFICATION QUEUED")

            except queue.Full:

                print("AI REQUEST ALREADY QUEUED")


# ==================================================
# 6. SEND AI RESULT
# ==================================================

def publish_ai_result(client, result):

    if not is_armed():
        return False

    if not connected_event.is_set():
        print("MQTT NOT CONNECTED")
        return False

    info = client.publish(
        TOPIC_AI_RESULT,
        result,
        qos=0,
        retain=False
    )

    if info.rc == mqtt.MQTT_ERR_SUCCESS:

        print("AI RESULT SENT:", result)
        return True

    print("AI PUBLISH FAILED:", info.rc)

    return False


# ==================================================
# 7. CAMERA + YOLO VERIFICATION
# ==================================================

def verify_camera(client, model):

    print("\n================================")
    print("STARTING CAMERA VERIFICATION")
    print("================================")

    if not is_armed():
        return

    cap = cv2.VideoCapture(
        CAMERA_ID,
        cv2.CAP_DSHOW
    )

    if not cap.isOpened():

        cap.release()

        cap = cv2.VideoCapture(CAMERA_ID)

    if not cap.isOpened():

        print("CAMERA ERROR")

        cap.release()

        publish_ai_result(
            client,
            "AI_ERROR"
        )

        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except:
        pass

    start_time = time.monotonic()

    person_hits = 0
    frames_read = 0

    final_result = "NO_PERSON"
    snapshot_path = None

    try:

        while (
            time.monotonic() - start_time
            < VERIFY_SECONDS
        ):

            if not is_armed():

                print("SYSTEM DISARMED - CANCEL")

                final_result = None
                break

            ret, frame = cap.read()

            if not ret:

                print("CAMERA FRAME ERROR")

                final_result = "AI_ERROR"
                break

            frames_read += 1

            results = model.predict(
                source=frame,
                imgsz=IMAGE_SIZE,
                conf=CONFIDENCE,
                classes=[0],
                device="cpu",
                verbose=False
            )

            result = results[0]

            person_detected = (
                result.boxes is not None
                and len(result.boxes) > 0
            )

            if person_detected:

                person_hits += 1

            annotated = result.plot()

            # Confirm person
            if (
                person_hits >= PERSON_HITS_REQUIRED
                and snapshot_path is None
            ):

                timestamp_file = datetime.now().strftime(
                    "%Y%m%d_%H%M%S_%f"
                )

                snapshot_path = os.path.join(
                    "captures",
                    f"person_{timestamp_file}.jpg"
                )

                saved = cv2.imwrite(
                    snapshot_path,
                    annotated
                )

                if not saved:
                    snapshot_path = None

                final_result = "PERSON"

                print("PERSON CONFIRMED!")

            elapsed = time.monotonic() - start_time

            cv2.putText(
                annotated,
                "SMART AI SECURITY",
                (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 255, 255),
                2
            )

            cv2.putText(
                annotated,
                f"PERSON HITS: {person_hits}",
                (10, 60),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 255, 0),
                2
            )

            cv2.putText(
                annotated,
                f"TIME: {elapsed:.1f}s",
                (10, 90),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 0),
                2
            )

            cv2.imshow(
                "SMART AI SECURITY",
                annotated
            )

            if cv2.waitKey(1) & 0xFF == ord("q"):

                print("MANUAL CAMERA CANCEL")

                final_result = "AI_ERROR"
                break

        if frames_read == 0:

            final_result = "AI_ERROR"

    except Exception as error:

        print("YOLO ERROR:", error)

        final_result = "AI_ERROR"

    finally:

        cap.release()
        cv2.destroyAllWindows()

    print("CAMERA CLOSED")

    if final_result is None:
        return

    # Send result to ESP32
    published = publish_ai_result(
        client,
        final_result
    )

    # Telegram alert only when PERSON is confirmed
    if published and final_result == "PERSON":

        timestamp = datetime.now().astimezone().strftime(
            "%d/%m/%Y %H:%M:%S"
        )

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

            notify_photo(
                snapshot_path,
                caption
            )

        else:

            notify_text(caption)

    print("VERIFICATION RESULT:", final_result)


# ==================================================
# 8. MAIN PROGRAM
# ==================================================

def main():

    loop_started = False

    # Telegram worker
    if TELEGRAM_ENABLED:

        threading.Thread(
            target=telegram_worker,
            daemon=True
        ).start()

        print("TELEGRAM READY")

    else:

        print("TELEGRAM NOT CONFIGURED")

    # MQTT client
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
        protocol=mqtt.MQTTv311
    )

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    # Automatic reconnect delay
    client.reconnect_delay_set(
        min_delay=2,
        max_delay=30
    )

    try:

        print("CONNECTING MQTT...")

        # Retry initial connection
        while not shutdown_event.is_set():

            try:

                client.connect(
                    BROKER,
                    PORT,
                    keepalive=60
                )

                break

            except Exception as error:

                print("MQTT INITIAL CONNECTION ERROR:", error)

                time.sleep(5)

        if shutdown_event.is_set():
            return

        client.loop_start()
        loop_started = True

        if not connected_event.wait(timeout=15):

            raise RuntimeError(
                "MQTT CONNECTION TIMEOUT"
            )

        # Load YOLO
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

                event_time = motion_queue.get(
                    timeout=1
                )

            except queue.Empty:

                continue

            # Ignore old events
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

                verify_camera(
                    client,
                    model
                )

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

        cv2.destroyAllWindows()

        print("AI SYSTEM STOPPED")


if __name__ == "__main__":

    main()
