import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

# Nap bien moi truong tu .env (khong bao gio gui token/mat khau ra giao dien web)
load_dotenv(dotenv_path=ENV_PATH)

HOST = "127.0.0.1"
PORT = 5000

CAPTURES_DIR = BASE_DIR / "captures"
PID_FILE = BASE_DIR / ".web.pid"
YOLO_MODEL_PATH = BASE_DIR / "yolov8n.pt"
AI_SCRIPT_NAME = "ai_mqtt_camera.py"

# Cau hinh MQTT Broker doc chung tu .env
MQTT_BROKER = os.getenv("MQTT_BROKER", "192.168.1.7").strip()
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))

# Client ID rieng cho Web Control Center (khac voi ESP32 va AI Camera)
MQTT_CLIENT_ID = "smartai_web_control_01"

TOPIC_CMD = "smartsecurity/system/cmd"
TOPIC_STATUS = "smartsecurity/device/status"
TOPIC_PIR = "smartsecurity/device/pir"
TOPIC_ALARM = "smartsecurity/device/alarm"
TOPIC_AI_RESULT = "smartsecurity/ai/result"
TOPIC_HEARTBEAT = "smartsecurity/device/heartbeat"

VALID_COMMANDS = ("ARM", "RESET", "DISARM")


def get_telegram_credentials() -> tuple[str, list[str]]:
    """Tra ve (bot_token, danh_sach_chat_id) chi dung o phia backend."""
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    raw_chat_ids = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    chat_ids = [cid.strip() for cid in raw_chat_ids.split(",") if cid.strip()]
    return token, chat_ids


def is_telegram_configured() -> bool:
    token, chat_ids = get_telegram_credentials()
    return bool(token and chat_ids)
