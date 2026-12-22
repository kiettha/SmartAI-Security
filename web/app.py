import ipaddress
import os
import secrets
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    jsonify,
    render_template,
    request,
    send_from_directory,
    session,
)

from web import config, database
from web.mqtt_service import MqttSecurityService
from web.telegram_service import TelegramSecurityService

app = Flask(
    __name__,
    template_folder="templates",
    static_folder="static",
)
app.config["SECRET_KEY"] = secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Strict"

# Initialize SQLite schema
database.init_db()

# Initialize single MQTT & Telegram services
mqtt_service = MqttSecurityService()
telegram_service = TelegramSecurityService(mqtt_service)
mqtt_service.set_notify_callback(telegram_service.notify_event)

_services_started = False


def start_background_services() -> None:
    global _services_started
    if _services_started:
        return
    _services_started = True
    mqtt_service.start()
    telegram_service.start()


def _allowed_hosts() -> set[str]:
    return {
        f"127.0.0.1:{config.PORT}",
        f"localhost:{config.PORT}",
        "127.0.0.1",
        "localhost",
    }


def _get_or_create_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.context_processor
def inject_globals():
    return {
        "csrf_token": _get_or_create_csrf_token(),
        "app_name": "SMART AI SECURITY",
    }


@app.before_request
def enforce_localhost_security():
    host = (request.host or "").lower()
    if host not in _allowed_hosts():
        return jsonify({"ok": False, "error": "Forbidden host header."}), 403

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if origin:
            parsed = urlparse(origin)
            if parsed.netloc.lower() not in _allowed_hosts():
                return jsonify({"ok": False, "error": "Forbidden request origin."}), 403

        referer = request.headers.get("Referer")
        if referer and not origin:
            parsed_ref = urlparse(referer)
            if parsed_ref.netloc.lower() not in _allowed_hosts():
                return jsonify({"ok": False, "error": "Forbidden referer."}), 403

        expected = session.get("csrf_token")
        provided = request.headers.get("X-CSRF-Token")
        if not expected or not provided or not secrets.compare_digest(expected, provided):
            return jsonify({"ok": False, "error": "Invalid or missing CSRF token."}), 403


# ==================================================
# HTML PAGES
# ==================================================


@app.route("/")
def index_page():
    return render_template("index.html", active_page="overview")


@app.route("/camera")
def camera_page():
    return render_template("camera.html", active_page="camera")


@app.route("/history")
def history_page():
    return render_template("history.html", active_page="history")


@app.route("/devices")
def devices_page():
    return render_template("devices.html", active_page="devices")


@app.route("/settings")
def settings_page():
    return render_template("settings.html", active_page="settings")


# ==================================================
# REST API - STATUS & CONTROL
# ==================================================


@app.route("/api/status", methods=["GET"])
def api_status():
    tg_status = telegram_service.get_status_label()
    snapshot = mqtt_service.get_snapshot(telegram_status=tg_status)
    stats = database.get_event_stats()
    snapshot["stats"] = stats
    return jsonify(snapshot)


@app.route("/api/control/arm", methods=["POST"])
def api_control_arm():
    result = mqtt_service.send_command("ARM", source="WEB")
    status_code = 200 if result["ok"] else 400
    return jsonify(result), status_code


@app.route("/api/control/reset", methods=["POST"])
def api_control_reset():
    result = mqtt_service.send_command("RESET", source="WEB")
    status_code = 200 if result["ok"] else 400
    return jsonify(result), status_code


@app.route("/api/control/disarm", methods=["POST"])
def api_control_disarm():
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return jsonify({"ok": False, "error": "Confirmation required before DISARM."}), 400
    result = mqtt_service.send_command("DISARM", source="WEB")
    status_code = 200 if result["ok"] else 400
    return jsonify(result), status_code


# ==================================================
# REST API - CAMERA & AI & CAPTURES
# ==================================================


@app.route("/api/ai/status", methods=["GET"])
def api_ai_status():
    snap = mqtt_service.get_snapshot(telegram_status=telegram_service.get_status_label())
    settings = database.get_settings()
    return jsonify(
        {
            "ok": True,
            "system": snap["system"],
            "mqtt_status": snap["mqtt"]["status"],
            "esp32_status": snap["esp32"]["status"],
            "latest_capture": snap["latest_capture"],
            "recent_captures": mqtt_service.list_recent_captures(limit=12),
            "ai_config": {
                "camera_index": settings["camera_index"],
                "yolo_confidence": settings["yolo_confidence"],
                "ai_verify_duration": settings["ai_verify_duration"],
                "model_name": "yolov8n.pt",
            },
        }
    )


@app.route("/api/captures", methods=["GET"])
def api_captures_list():
    captures = mqtt_service.list_recent_captures(limit=24)
    return jsonify({"ok": True, "items": captures})


@app.route("/api/captures/<path:filename>", methods=["GET"])
def api_capture_file(filename: str):
    # Prevent path traversal and disallow non-image extensions
    safe_name = Path(filename).name
    if safe_name != filename or "/" in filename or "\\" in filename:
        abort(403)
    if Path(safe_name).suffix.lower() not in (".jpg", ".jpeg", ".png"):
        abort(403)

    captures_dir = mqtt_service.get_captures_dir()
    target = (captures_dir / safe_name).resolve()
    try:
        target.relative_to(captures_dir.resolve())
    except ValueError:
        abort(403)

    if not target.is_file():
        abort(404)

    return send_from_directory(str(captures_dir), safe_name)


# ==================================================
# REST API - EVENT HISTORY (SQLITE)
# ==================================================


@app.route("/api/history", methods=["GET"])
def api_history_list():
    date_from = request.args.get("date_from") or None
    date_to = request.args.get("date_to") or None
    event_type = request.args.get("event_type") or None
    search = request.args.get("search") or None

    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    try:
        per_page = int(request.args.get("per_page", 15))
    except ValueError:
        per_page = 15

    result = database.get_events(
        date_from=date_from,
        date_to=date_to,
        event_type=event_type,
        search=search,
        page=page,
        per_page=per_page,
    )
    result["event_types"] = database.get_event_types()
    result["ok"] = True
    return jsonify(result)


@app.route("/api/history", methods=["DELETE"])
def api_history_clear():
    body = request.get_json(silent=True) or {}
    if body.get("confirm") != "CLEAR_HISTORY":
        return jsonify({"ok": False, "error": "Explicit confirmation required."}), 400
    deleted = database.clear_events()
    database.insert_event(
        "SYSTEM_START",
        f"Event history cleared by user ({deleted} records removed).",
        source="WEB",
    )
    return jsonify({"ok": True, "deleted": deleted})


# ==================================================
# REST API - DEVICES & MQTT CHECK
# ==================================================


@app.route("/api/mqtt/check", methods=["GET"])
def api_mqtt_check():
    snap = mqtt_service.get_snapshot(telegram_status=telegram_service.get_status_label())
    return jsonify({"ok": True, "mqtt": snap["mqtt"]})


@app.route("/api/devices", methods=["GET"])
def api_devices():
    snap = mqtt_service.get_snapshot(telegram_status=telegram_service.get_status_label())
    tg_info = telegram_service.get_status_info()
    mqtt_info = snap["mqtt"]
    esp_info = snap["esp32"]
    sys_info = snap["system"]

    esp_connected = esp_info["status"] == "Connected"
    esp_status = "Connected" if esp_connected else "Unknown"

    if sys_info["pir"] in ("MOTION", "CLEAR") and esp_connected:
        pir_status = "Connected"
    elif esp_connected:
        pir_status = "Connected"
    else:
        pir_status = "Unknown"

    if esp_connected:
        oled_status = "Connected"
        led_status = "Connected"
        buzzer_status = "Connected"
    else:
        oled_status = "Unknown"
        led_status = "Unknown"
        buzzer_status = "Unknown"

    if mqtt_info["status"] == "Connected":
        broker_status = "Connected"
    elif mqtt_info["status"] == "Error":
        broker_status = "Error"
    else:
        broker_status = "Disconnected"

    if sys_info["ai_state"] == "AI_ERROR":
        camera_dev_status = "Error"
    elif sys_info["ai_process_running"]:
        camera_dev_status = "Connected"
    else:
        camera_dev_status = "Disconnected"

    yolo_exists = sys_info["yolo_model_exists"]
    if not yolo_exists:
        yolo_dev_status = "Error"
    elif sys_info["ai_process_running"]:
        yolo_dev_status = "Connected"
    else:
        yolo_dev_status = "Disconnected"

    if not tg_info["configured"]:
        tg_dev_status = "Error"
    elif tg_info["status"] == "Connected":
        tg_dev_status = "Connected"
    elif tg_info["status"] == "Error":
        tg_dev_status = "Error"
    else:
        tg_dev_status = "Disconnected"

    devices = [
        {
            "id": "esp32",
            "name": "ESP32 Controller",
            "category": "Microcontroller (MicroPython)",
            "status": esp_status,
            "detail": (
                f"Client ID: smartai_esp32_main | Last seen: {esp_info['last_seen']}"
                if esp_connected
                else "Unverified: ESP32 has not published a message since Web Control started."
            ),
            "meta": "Topic: smartsecurity/device/status",
        },
        {
            "id": "pir",
            "name": "PIR Motion Sensor",
            "category": "GPIO14 Input",
            "status": pir_status,
            "detail": f"Current state: {sys_info['pir']}" if esp_connected else "Waiting for ESP32 telemetry",
            "meta": "Topic: smartsecurity/device/pir",
        },
        {
            "id": "oled",
            "name": "OLED SSD1306 Display",
            "category": "SoftI2C (GPIO21 / GPIO22)",
            "status": oled_status,
            "detail": f"Displaying: {sys_info['detail']}" if esp_connected else "Unverified until ESP32 responds",
            "meta": "128x64 I2C OLED",
        },
        {
            "id": "led",
            "name": "Warning LED",
            "category": "GPIO26 Output",
            "status": led_status,
            "detail": f"Output: {'ON' if sys_info['alarm'] == 'ON' else 'OFF'}" if esp_connected else "Unverified until ESP32 responds",
            "meta": "Synchronized with alarm state",
        },
        {
            "id": "buzzer",
            "name": "Alarm Buzzer",
            "category": "GPIO25 Output",
            "status": buzzer_status,
            "detail": f"Output: {'ACTIVE' if sys_info['alarm'] == 'ON' else 'OFF'}" if esp_connected else "Unverified until ESP32 responds",
            "meta": "Topic: smartsecurity/device/alarm",
        },
        {
            "id": "mqtt",
            "name": "Mosquitto MQTT Broker",
            "category": "Local Message Broker",
            "status": broker_status,
            "detail": f"{mqtt_info['broker']}:{mqtt_info['port']} (MQTT 3.1.1)",
            "meta": f"Web Client ID: {mqtt_info['client_id']}",
        },
        {
            "id": "camera",
            "name": "AI Camera Service",
            "category": "OpenCV (ai_mqtt_camera.py)",
            "status": camera_dev_status,
            "detail": (
                f"Process active | Camera state: {sys_info['camera']}"
                if sys_info["ai_process_running"]
                else "ai_mqtt_camera.py is not currently running"
            ),
            "meta": "Trigger-on-PIR mode (no continuous lock)",
        },
        {
            "id": "yolo",
            "name": "YOLOv8n Detection Engine",
            "category": "CPU Inference (yolov8n.pt)",
            "status": yolo_dev_status,
            "detail": (
                f"Model loaded | Last result: {sys_info['ai_last_result'] or 'None'}"
                if yolo_exists
                else "yolov8n.pt file missing!"
            ),
            "meta": "Topic: smartsecurity/ai/result",
        },
        {
            "id": "telegram",
            "name": "Telegram Bot Gateway",
            "category": "Remote Alert & Command Bot",
            "status": tg_dev_status,
            "detail": (
                f"@{tg_info['bot_username']} | Authorized chats: {tg_info['authorized_chats_count']}"
                if tg_info["bot_username"]
                else (tg_info["last_error"] or tg_info["status"])
            ),
            "meta": "Commands: /start /arm /disarm /reset /status",
        },
    ]

    return jsonify(
        {
            "ok": True,
            "devices": devices,
            "heartbeat_note": (
                "ESP32 firmware (smartsecurity_ai_esp32.py) currently sends MQTT protocol keepalive pings "
                "without a periodic status topic heartbeat. Therefore, ESP32 status starts as Unknown after "
                "dashboard startup until an event or command response arrives. Recommended non-breaking enhancement: "
                "add an MQTT LWT (Last Will and Testament) + periodic 30s heartbeat publish on smartsecurity/device/heartbeat."
            ),
        }
    )


# ==================================================
# REST API - SETTINGS (NO SECRETS EXPOSED)
# ==================================================


@app.route("/api/settings", methods=["GET"])
def api_settings_get():
    settings = database.get_settings()
    tg_info = telegram_service.get_status_info()
    return jsonify(
        {
            "ok": True,
            "settings": settings,
            "telegram": {
                "configured": tg_info["configured"],
                "status": tg_info["status"],
                "bot_username": tg_info["bot_username"],
                "authorized_chats_count": tg_info["authorized_chats_count"],
                "env_masked": "Configured in .env (protected)" if tg_info["configured"] else "Missing in .env",
            },
        }
    )


@app.route("/api/settings", methods=["POST"])
def api_settings_save():
    data = request.get_json(silent=True) or {}
    errors = []
    cleaned = {}

    # Validate MQTT Broker IP / hostname
    broker = str(data.get("mqtt_broker", "")).strip()
    if not broker or len(broker) > 120 or any(c.isspace() for c in broker):
        errors.append("MQTT Broker IP/hostname is invalid.")
    else:
        try:
            ipaddress.ip_address(broker)
        except ValueError:
            # Allow valid local hostnames such as localhost
            if not all(ch.isalnum() or ch in ".-_" for ch in broker):
                errors.append("MQTT Broker must be a valid IP address or hostname.")
        cleaned["mqtt_broker"] = broker

    # Validate MQTT Port
    try:
        port = int(data.get("mqtt_port", 1883))
        if not (1 <= port <= 65535):
            raise ValueError()
        cleaned["mqtt_port"] = port
    except (TypeError, ValueError):
        errors.append("MQTT Port must be an integer between 1 and 65535.")

    # Validate Camera Index
    try:
        cam_idx = int(data.get("camera_index", 0))
        if not (0 <= cam_idx <= 10):
            raise ValueError()
        cleaned["camera_index"] = cam_idx
    except (TypeError, ValueError):
        errors.append("Camera Index must be an integer between 0 and 10.")

    # Validate YOLO Confidence
    try:
        conf = float(data.get("yolo_confidence", 0.45))
        if not (0.1 <= conf <= 0.95):
            raise ValueError()
        cleaned["yolo_confidence"] = round(conf, 2)
    except (TypeError, ValueError):
        errors.append("YOLO Confidence must be between 0.10 and 0.95.")

    # Validate AI Verify Duration
    try:
        dur = int(data.get("ai_verify_duration", 10))
        if not (3 <= dur <= 30):
            raise ValueError()
        cleaned["ai_verify_duration"] = dur
    except (TypeError, ValueError):
        errors.append("AI Verification Duration must be between 3 and 30 seconds.")

    # Telegram notifications toggle
    cleaned["telegram_notifications_enabled"] = bool(
        data.get("telegram_notifications_enabled", True)
    )

    # Validate captures_dir stays inside BASE_DIR
    raw_cap = str(data.get("captures_dir", str(config.CAPTURES_DIR))).strip()
    try:
        cap_resolved = Path(raw_cap).resolve()
        cap_resolved.relative_to(config.BASE_DIR.resolve())
        cleaned["captures_dir"] = str(cap_resolved)
    except ValueError:
        errors.append("Captures directory must remain inside C:\\SmartAI-Security.")

    # Database path remains fixed for integrity
    cleaned["database_path"] = str(config.DATABASE_PATH)

    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    saved = database.update_settings(cleaned)
    os.makedirs(saved["captures_dir"], exist_ok=True)
    mqtt_service.reconfigure(saved["mqtt_broker"], saved["mqtt_port"])

    database.insert_event(
        "SYSTEM_START",
        f"Configuration updated (Broker {saved['mqtt_broker']}:{saved['mqtt_port']}, YOLO conf {saved['yolo_confidence']}).",
        source="WEB",
    )

    return jsonify({"ok": True, "settings": saved})


def main():
    pid_file = config.DATABASE_DIR / "web.pid"
    config.DATABASE_DIR.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    start_background_services()
    try:
        app.run(
            host=config.HOST,
            port=config.PORT,
            debug=False,
            use_reloader=False,
            threaded=True,
        )
    finally:
        telegram_service.stop()
        mqtt_service.stop()
        try:
            if pid_file.exists():
                pid_file.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
