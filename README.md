# SMART AI SECURITY – Local Control Center

Hệ thống giám sát & cảnh báo an ninh thông minh tích hợp **ESP32 (MicroPython)**, **PIR Motion Sensor**, **YOLOv8n AI Camera**, **MQTT (Mosquitto)**, **Telegram Bot** và **Web Control Center** chạy cục bộ (`http://127.0.0.1:5000`).

> **Local Only:** Web chỉ lắng nghe trên `127.0.0.1:5000`, không dùng cloud và không cần database rời (lịch sử chính được gửi kèm ảnh trực tiếp qua Telegram, web lưu 20 sự kiện gần nhất trên RAM).

---

## Cấu trúc dự án

```text
C:\SmartAI-Security
├── .env                        # Biến môi trường thật (token Telegram, IP Broker, Camera...)
├── .env.example                # File mẫu cấu hình .env
├── esp32_secrets.py            # Wi-Fi & MQTT Broker nạp lên ESP32 (không commit)
├── esp32_secrets.example.py    # File mẫu esp32_secrets.py
├── mosquitto.conf              # Cấu hình Mosquitto MQTT Broker cục bộ (port 1883)
├── smartsecurity_ai_esp32.py   # Firmware MicroPython cho ESP32 (PIR, OLED, LED, Buzzer, LWT)
├── ai_mqtt_camera.py           # Worker Camera + YOLOv8n (bật 10s khi có PIR, thấy người báo ngay)
├── captures/                   # Ảnh chụp phát hiện người (tự giữ tối đa MAX_CAPTURES ảnh)
├── tests/                      # Các script kiểm thử rời (camera, mqtt, esp32, telegram)
├── web/
│   ├── config.py               # Đọc .env & khai báo MQTT topics
│   ├── mqtt_service.py         # Kết nối MQTT, đồng bộ trạng thái & log 20 sự kiện trên RAM
│   ├── telegram_service.py     # Polling lệnh Telegram (/arm, /disarm, /reset, /status)
│   ├── app.py                  # Flask server, REST API & bảo mật localhost/CSRF
│   ├── templates/index.html    # Giao diện điều khiển 1 trang duy nhất
│   └── static/                 # css/style.css, js/app.js
├── start.bat                   # Khởi động Web Control Center
└── stop.bat                    # Dừng riêng Web Control Center
```

---

## Giao thức MQTT & Client IDs

* **Broker mặc định:** `192.168.1.7:1883` (`MQTT 3.1.1`, cấu hình trong `.env` và `esp32_secrets.py`)
* **Client IDs (không được trùng):**
  * ESP32: `smartai_esp32_main`
  * AI Camera: `smartai_camera_ai_01`
  * Web Control Center: `smartai_web_control_01`
* **Topics:**
  * `smartsecurity/system/cmd`: `ARM`, `RESET`, `DISARM`
  * `smartsecurity/device/status`: `ONLINE_DISARMED`, `ARMED`, `DISARMED`, `VERIFYING`, `AI_CONFIRMED`, `AI_REJECTED`, `AI_ERROR`, `AI_TIMEOUT`, `OFFLINE`
  * `smartsecurity/device/heartbeat`: `ONLINE` (mỗi 30s) / `OFFLINE` (Last Will & Testament)
  * `smartsecurity/device/pir`: `MOTION`, `CLEAR`
  * `smartsecurity/device/alarm`: `ON`, `OFF`
  * `smartsecurity/ai/result`: `PERSON`, `NO_PERSON`, `AI_ERROR`

---

## Cách khởi chạy hệ thống

1. **Khởi động Mosquitto Broker** (port `1883`):
   ```bat
   mosquitto -c C:\SmartAI-Security\mosquitto.conf
   ```
2. **Nạp lên ESP32** hai file `esp32_secrets.py` và `smartsecurity_ai_esp32.py` (cùng thư viện `ssd1306.py` nếu chưa có trên mạch) rồi cấp nguồn.
3. **Chạy AI Camera Worker:**
   ```bat
   cd /d C:\SmartAI-Security
   .venv\Scripts\python.exe ai_mqtt_camera.py
   ```
4. **Chạy Web Control Center:**
   Mở `start.bat` (hoặc chạy trong terminal) rồi truy cập **http://127.0.0.1:5000**.
   Để dừng riêng Web mà không ảnh hưởng camera/Mosquitto, chạy `stop.bat`.

---

## Lệnh điều khiển qua Telegram

Cấu hình `TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID` trong `.env`.
* `/start` – Xem danh sách lệnh
* `/arm` – Bật chế độ bảo vệ
* `/disarm` – Tắt chế độ bảo vệ
* `/reset` – Tắt còi/LED báo động nhưng giữ nguyên chế độ hiện tại
* `/status` – Xem trạng thái ESP32, MQTT, PIR, Alarm và AI Camera
