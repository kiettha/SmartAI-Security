# SMART AI SECURITY – Local Control Center

A local-first web control center for the **SMART AI SECURITY** IoT & AI surveillance system, built with **Python Flask**, **Paho MQTT**, **SQLite**, **YOLOv8n**, and **Telegram Bot** integration.

> **Local Only:** Binds strictly to `http://127.0.0.1:5000` with no cloud database, no cloud MQTT, and no external hosting dependencies.

---

## Project Structure

```
C:\SmartAI-Security
├── .venv/                  # Python 3.14 virtual environment
├── .env                    # Secret credentials (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)
├── mosquitto.conf          # Local Mosquitto broker configuration (port 1883)
├── ai_mqtt_camera.py       # Existing PIR-triggered OpenCV + YOLOv8n verification worker
├── dashboard.py            # Legacy Tkinter desktop dashboard (preserved)
├── captures/               # Annotated YOLO person snapshots (person_*.jpg)
├── database/
│   └── security.db         # SQLite event history & non-secret settings
├── web/
│   ├── app.py              # Flask server, REST APIs, localhost & CSRF protection
│   ├── config.py           # Configuration & .env loader (secrets kept backend-only)
│   ├── database.py         # Thread-safe SQLite manager
│   ├── mqtt_service.py     # Dedicated MQTT client (Client ID: smartai_web_control_01)
│   ├── telegram_service.py # Single-worker Telegram bot polling & alerts
│   ├── templates/          # base.html, index.html, camera.html, history.html, devices.html, settings.html
│   └── static/             # style.css, app.js, dashboard.js, camera.js
├── requirements.txt
├── start.bat
└── stop.bat
```

---

## MQTT Protocol & Client IDs

- **Broker:** `192.168.1.7:1883` (`MQTT 3.1.1`)
- **Client IDs (must stay unique):**
  - ESP32: `smartai_esp32_main`
  - AI Camera: `smartai_camera_ai_01`
  - Web Control Center: `smartai_web_control_01`
- **Topics:**
  - `smartsecurity/system/cmd` (`ARM`, `RESET`, `DISARM` — published with `retain=False`)
  - `smartsecurity/device/status` (`ONLINE_DISARMED`, `ARMED`, `DISARMED`, `VERIFYING`, `AI_CONFIRMED`, `AI_REJECTED`, `AI_ERROR`, `AI_TIMEOUT`)
  - `smartsecurity/device/pir` (`MOTION`, `CLEAR`)
  - `smartsecurity/device/alarm` (`ON`, `OFF`)
  - `smartsecurity/ai/result` (`PERSON`, `NO_PERSON`, `AI_ERROR`)

---

## How to Start the Full System

1. **Start Mosquitto Broker** (local LAN on port `1883`):
   ```bat
   mosquitto -c C:\SmartAI-Security\mosquitto.conf
   ```
2. **Power on ESP32** running `smartsecurity_ai_esp32.py`.
3. **Start AI Camera Worker** (if not already running):
   ```bat
   cd /d C:\SmartAI-Security
   .venv\Scripts\python.exe ai_mqtt_camera.py
   ```
4. **Start Web Control Center**:
   Double-click `start.bat` or run:
   ```bat
   C:\SmartAI-Security\start.bat
   ```
   Then open **http://127.0.0.1:5000** in your browser.

To stop only the Web Control Center safely without affecting `ai_mqtt_camera.py` or `mosquitto`:
```bat
C:\SmartAI-Security\stop.bat
```

---

## Telegram Remote Control

Configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` inside `.env` (never exposed to the frontend).

Supported commands for authorized Chat IDs:
- `/start` – Show help and available commands
- `/arm` – Send `ARM` command and confirm ESP32 status
- `/disarm` – Send `DISARM` command and confirm ESP32 status
- `/reset` – Send `RESET` command to silence alarm while preserving mode
- `/status` – Query current Security Mode, ESP32, MQTT, PIR, Alarm, and AI Camera status

Unauthorized Chat IDs receive an access-denied reply and are logged in SQLite.

---

## Security Notes

- Binds only to `127.0.0.1:5000` (never `0.0.0.0`).
- Enforces `Host`, `Origin`/`Referer`, and `X-CSRF-Token` validation on state-changing requests.
- Serves snapshots strictly from `captures/` with path-traversal protection.
- Never stores or exposes `.env` tokens or passwords in SQLite, HTML, or JavaScript.
- Does not auto-ARM on startup; state reflects real ESP32 MQTT telemetry.
