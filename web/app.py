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

from web import config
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

# Khoi tao 1 MQTT client va 1 Telegram bot duy nhat cho web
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
    return {"csrf_token": _get_or_create_csrf_token()}


@app.before_request
def enforce_localhost_security():
    """Chi cho phep truy cap tu localhost va kiem tra CSRF voi cac request thay doi trang thai."""
    host = (request.host or "").lower()
    if host not in _allowed_hosts():
        return jsonify({"ok": False, "error": "Forbidden host header."}), 403

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc.lower() not in _allowed_hosts():
            return jsonify({"ok": False, "error": "Forbidden request origin."}), 403

        referer = request.headers.get("Referer")
        if referer and not origin and urlparse(referer).netloc.lower() not in _allowed_hosts():
            return jsonify({"ok": False, "error": "Forbidden referer."}), 403

        expected = session.get("csrf_token")
        provided = request.headers.get("X-CSRF-Token")
        if not expected or not provided or not secrets.compare_digest(expected, provided):
            return jsonify({"ok": False, "error": "Invalid or missing CSRF token."}), 403


# ==================================================
# TRANG WEB DUY NHAT & REST API
# ==================================================


@app.route("/")
def index_page():
    return render_template("index.html")


@app.route("/api/status", methods=["GET"])
def api_status():
    tg_status = telegram_service.get_status_label()
    return jsonify(mqtt_service.get_snapshot(telegram_status=tg_status))


@app.route("/api/control/arm", methods=["POST"])
def api_control_arm():
    result = mqtt_service.send_command("ARM", source="WEB")
    return jsonify(result), (200 if result["ok"] else 400)


@app.route("/api/control/reset", methods=["POST"])
def api_control_reset():
    result = mqtt_service.send_command("RESET", source="WEB")
    return jsonify(result), (200 if result["ok"] else 400)


@app.route("/api/control/disarm", methods=["POST"])
def api_control_disarm():
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return jsonify({"ok": False, "error": "Can xac nhan truoc khi tat bao ve (DISARM)."}), 400
    result = mqtt_service.send_command("DISARM", source="WEB")
    return jsonify(result), (200 if result["ok"] else 400)


@app.route("/api/captures/<path:filename>", methods=["GET"])
def api_capture_file(filename: str):
    """Phuc vu anh trong captures/ va chan path traversal (../)."""
    safe_name = Path(filename).name
    if safe_name != filename or "/" in filename or "\\" in filename:
        abort(403)
    if Path(safe_name).suffix.lower() not in (".jpg", ".jpeg", ".png"):
        abort(403)

    captures_dir = config.CAPTURES_DIR.resolve()
    target = (captures_dir / safe_name).resolve()
    try:
        target.relative_to(captures_dir)
    except ValueError:
        abort(403)

    if not target.is_file():
        abort(404)

    return send_from_directory(str(captures_dir), safe_name)


def main():
    config.PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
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
            if config.PID_FILE.exists():
                config.PID_FILE.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
