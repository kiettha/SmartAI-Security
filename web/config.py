import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

# Load environment variables without ever exposing secrets to the frontend
load_dotenv(dotenv_path=ENV_PATH)

HOST = "127.0.0.1"
PORT = 5000

CAPTURES_DIR = BASE_DIR / "captures"
DATABASE_DIR = BASE_DIR / "database"
DATABASE_PATH = DATABASE_DIR / "security.db"
YOLO_MODEL_PATH = BASE_DIR / "yolov8n.pt"
AI_SCRIPT_NAME = "ai_mqtt_camera.py"

# Fixed MQTT identifiers & topics (preserve existing hardware/AI protocol)
MQTT_CLIENT_ID = "smartai_web_control_01"
TOPIC_CMD = "smartsecurity/system/cmd"
TOPIC_STATUS = "smartsecurity/device/status"
TOPIC_PIR = "smartsecurity/device/pir"
TOPIC_ALARM = "smartsecurity/device/alarm"
TOPIC_AI_RESULT = "smartsecurity/ai/result"

VALID_COMMANDS = ("ARM", "RESET", "DISARM")

DEFAULT_SETTINGS = {
    "mqtt_broker": "192.168.1.7",
    "mqtt_port": 1883,
    "camera_index": 0,
    "yolo_confidence": 0.45,
    "ai_verify_duration": 10,
    "telegram_notifications_enabled": True,
    "captures_dir": str(CAPTURES_DIR),
    "database_path": str(DATABASE_PATH),
}


def get_telegram_credentials():
    """Return (bot_token, authorized_chat_ids) strictly for backend use."""
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    raw_chat_ids = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    chat_ids = [
        cid.strip()
        for cid in raw_chat_ids.split(",")
        if cid.strip()
    ]
    return token, chat_ids


def is_telegram_configured():
    token, chat_ids = get_telegram_credentials()
    return bool(token and chat_ids)
