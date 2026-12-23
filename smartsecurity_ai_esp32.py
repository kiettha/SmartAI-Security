import network
import time
from machine import Pin, SoftI2C
from umqtt.simple import MQTTClient
import ssd1306

# Tach thong tin Wi-Fi / Broker sang esp32_secrets.py de khong lo mat khau trong code chinh
from esp32_secrets import SSID, PASSWORD, BROKER, PORT

# =====================================
# 1. CAU HINH HE THONG & MQTT TOPICS
# =====================================

CLIENT_ID = b"smartai_esp32_main"

TOPIC_CMD = b"smartsecurity/system/cmd"
TOPIC_STATUS = b"smartsecurity/device/status"
TOPIC_PIR = b"smartsecurity/device/pir"
TOPIC_ALARM = b"smartsecurity/device/alarm"
TOPIC_AI_RESULT = b"smartsecurity/ai/result"
TOPIC_HEARTBEAT = b"smartsecurity/device/heartbeat"

# Timeout cho AI dai hon thoi gian quet camera (10s) de tranh bao loi som khi camera khoi dong cham
VERIFY_TIMEOUT_MS = 15000
ALARM_DURATION_MS = 10000
PIR_LOG_INTERVAL_MS = 1000
# Loc nhieu PIR: tin hieu phai giu on dinh >= 150ms moi tinh la chuyen dong that
PIR_FILTER_MS = 150
PIR_WARMUP_SECONDS = 5
HEARTBEAT_INTERVAL_MS = 30000

# =====================================
# 2. KHOI TAO PHAN CUNG (GPIO & OLED)
# =====================================

pir = Pin(14, Pin.IN)
led = Pin(26, Pin.OUT)
buzzer = Pin(25, Pin.OUT)

i2c = SoftI2C(
    scl=Pin(21),
    sda=Pin(22),
    freq=100000,
)
oled = ssd1306.SSD1306_I2C(128, 64, i2c)

led.off()
buzzer.off()

# =====================================
# 3. TRANG THAI HE THONG
# =====================================

armed = False
alarm = False
alarm_started = 0

verification_pending = False
verification_started = 0

ai_fault = False

received_command = None
received_ai_result = None

wifi = network.WLAN(network.STA_IF)
wifi.active(True)
client = None

# =====================================
# 4. HIEN THI OLED & DIEU KHIEN NGO RA
# =====================================


def show_oled_message(line1, line2="", line3=""):
    oled.fill(0)
    oled.text(line1, 0, 12)
    if line2:
        oled.text(line2, 0, 30)
    if line3:
        oled.text(line3, 0, 48)
    oled.show()


def display_status():
    oled.fill(0)
    oled.text("SMART SECURITY", 0, 0)
    oled.text("----------------", 0, 12)

    if alarm:
        remaining = max(
            0,
            ALARM_DURATION_MS - time.ticks_diff(time.ticks_ms(), alarm_started),
        )
        seconds = (remaining + 999) // 1000
        oled.text("ALARM ACTIVE!", 0, 25)
        oled.text("PERSON DETECTED", 0, 38)
        oled.text("AUTO OFF: {}s".format(seconds), 0, 52)
    elif verification_pending:
        oled.text("VERIFYING AI...", 0, 27)
        oled.text("CAMERA CHECK", 0, 42)
        oled.text("ESP32 ONLINE", 0, 55)
    elif ai_fault:
        oled.text("AI CHECK FAILED", 0, 27)
        oled.text("CHECK CAMERA", 0, 42)
        oled.text("ESP32 ONLINE", 0, 55)
    elif armed:
        oled.text("SYSTEM ARMED", 0, 27)
        oled.text("MONITORING...", 0, 42)
        oled.text("ESP32 ONLINE", 0, 55)
    else:
        oled.text("SYSTEM DISARMED", 0, 27)
        oled.text("PROTECTION OFF", 0, 42)
        oled.text("ESP32 ONLINE", 0, 55)

    oled.show()


def apply_outputs():
    led.value(1 if alarm else 0)
    buzzer.value(1 if alarm else 0)


# =====================================
# 5. KET NOI WIFI & MQTT (TU DONG RECONNECT)
# =====================================


def ensure_wifi():
    """Ket noi Wi-Fi va tu thu lai neu bi mat ket noi (khong lam treo mach)."""
    if wifi.isconnected():
        return

    while not wifi.isconnected():
        show_oled_message("CONNECTING WIFI", "Waiting...")
        print("Connecting WiFi...")
        try:
            wifi.connect(SSID, PASSWORD)
        except Exception as err:
            print("WiFi connect error:", err)

        for _ in range(20):
            if wifi.isconnected():
                break
            time.sleep(1)

        if not wifi.isconnected():
            show_oled_message("WIFI RETRY...", "Check router")
            print("WiFi failed, retrying in 3s...")
            time.sleep(3)

    print("WIFI OK:", wifi.ifconfig()[0])


def mqtt_callback(topic, msg):
    global received_command, received_ai_result

    message = msg.decode().strip().upper()
    if topic == TOPIC_CMD:
        received_command = message
        print("MQTT COMMAND:", message)
    elif topic == TOPIC_AI_RESULT:
        received_ai_result = message
        print("AI RESULT:", message)


def safe_publish(topic, payload):
    """Gui MQTT an toan; tra ve False neu mat ket noi de vong lap tu reconnect."""
    if client is None:
        return False
    try:
        client.publish(topic, payload)
        return True
    except Exception as err:
        print("MQTT publish failed:", err)
        return False


def connect_mqtt(is_reconnect=False):
    """Ket noi MQTT kem LWT (Last Will) de bao OFFLINE ngay khi mach mat dien/mang."""
    global client

    while True:
        ensure_wifi()
        show_oled_message("CONNECTING MQTT", BROKER)
        print("Connecting MQTT...")

        try:
            if client is not None:
                try:
                    client.disconnect()
                except Exception:
                    pass

            new_client = MQTTClient(
                CLIENT_ID,
                BROKER,
                port=PORT,
                keepalive=60,
            )
            new_client.set_callback(mqtt_callback)
            # LWT: Neu ESP32 mat ket noi dot ngot, broker tu phat OFFLINE len topic heartbeat
            if hasattr(new_client, "set_last_will"):
                new_client.set_last_will(TOPIC_HEARTBEAT, b"OFFLINE")

            new_client.connect()
            new_client.subscribe(TOPIC_CMD)
            new_client.subscribe(TOPIC_AI_RESULT)
            client = new_client

            print("MQTT CONNECTED!")
            safe_publish(TOPIC_HEARTBEAT, b"ONLINE")
            if is_reconnect:
                safe_publish(TOPIC_STATUS, b"ARMED" if armed else b"DISARMED")
            else:
                safe_publish(TOPIC_STATUS, b"ONLINE_DISARMED")
            safe_publish(TOPIC_ALARM, b"ON" if alarm else b"OFF")
            display_status()
            return
        except Exception as err:
            print("MQTT connect failed, retry in 3s:", err)
            show_oled_message("MQTT RETRY...", str(err)[:16])
            time.sleep(3)


# =====================================
# 6. XU LY XAC MINH AI & BAO DONG
# =====================================


def start_verification():
    global verification_pending, verification_started, ai_fault, received_ai_result

    if not armed or alarm or verification_pending:
        return

    received_ai_result = None
    verification_pending = True
    verification_started = time.ticks_ms()
    ai_fault = False

    safe_publish(TOPIC_STATUS, b"VERIFYING")
    safe_publish(TOPIC_PIR, b"MOTION")
    print("PIR DETECTED - REQUEST AI CHECK")
    display_status()


def stop_alarm():
    global alarm, verification_pending, ai_fault

    alarm = False
    verification_pending = False
    ai_fault = False
    apply_outputs()

    safe_publish(TOPIC_ALARM, b"OFF")
    safe_publish(TOPIC_STATUS, b"ARMED" if armed else b"DISARMED")
    display_status()


# =====================================
# 7. KHOI DONG & LAM NONG CAM BIEN PIR
# =====================================

ensure_wifi()
connect_mqtt(is_reconnect=False)

print("PIR warming up...")
for remaining in range(PIR_WARMUP_SECONDS, 0, -1):
    show_oled_message("SMART SECURITY", "PIR WARMING UP", "WAIT: {}s".format(remaining))
    print("PIR WAIT:", remaining)
    try:
        client.check_msg()
    except Exception:
        pass
    time.sleep(1)

stable_state = pir.value()
candidate_state = stable_state
candidate_since = time.ticks_ms()

safe_publish(TOPIC_PIR, b"MOTION" if stable_state else b"CLEAR")
display_status()

print("================================")
print("SYSTEM READY! WAITING FOR ARM")
print("================================")

# =====================================
# 8. VONG LAP CHINH
# =====================================

last_ping = time.ticks_ms()
last_heartbeat = time.ticks_ms()
last_pir_log = time.ticks_ms()

try:
    while True:
        # Kiem tra ket noi mang & nhan lenh MQTT; neu rot se tu reconnect
        if not wifi.isconnected():
            connect_mqtt(is_reconnect=True)

        try:
            client.check_msg()
        except Exception as err:
            print("MQTT check_msg error:", err)
            connect_mqtt(is_reconnect=True)
            continue

        # ---------------------------------
        # XU LY LENH TU WEB / TELEGRAM
        # ---------------------------------
        if received_command is not None:
            command = received_command
            received_command = None

            if command == "ARM":
                armed = True
                stop_alarm()
                print("SYSTEM ARMED")
                if pir.value() == 1:
                    start_verification()
            elif command == "DISARM":
                armed = False
                stop_alarm()
                print("SYSTEM DISARMED")
            elif command == "RESET":
                stop_alarm()
                print("ALARM RESET")
            else:
                print("UNKNOWN COMMAND:", command)

        # ---------------------------------
        # XU LY KET QUA TU AI CAMERA
        # ---------------------------------
        if received_ai_result is not None:
            result = received_ai_result
            received_ai_result = None

            if verification_pending and armed:
                if result == "PERSON":
                    verification_pending = False
                    alarm = True
                    alarm_started = time.ticks_ms()
                    ai_fault = False
                    apply_outputs()

                    safe_publish(TOPIC_STATUS, b"AI_CONFIRMED")
                    safe_publish(TOPIC_ALARM, b"ON")
                    print("PERSON CONFIRMED - ALARM ON (10s)")
                elif result == "NO_PERSON":
                    verification_pending = False
                    alarm = False
                    ai_fault = False
                    apply_outputs()

                    safe_publish(TOPIC_STATUS, b"AI_REJECTED")
                    safe_publish(TOPIC_ALARM, b"OFF")
                    print("NO PERSON - ALARM CANCELLED")
                elif result == "AI_ERROR":
                    verification_pending = False
                    ai_fault = True
                    safe_publish(TOPIC_STATUS, b"AI_ERROR")
                    print("AI CAMERA ERROR!")
                else:
                    print("UNKNOWN AI RESULT:", result)

                display_status()
            else:
                print("IGNORED STALE AI RESULT:", result)

        # ---------------------------------
        # LOC NHIEU CAM BIEN PIR
        # ---------------------------------
        now = time.ticks_ms()
        current_state = pir.value()

        if current_state != candidate_state:
            candidate_state = current_state
            candidate_since = now
        elif (
            candidate_state != stable_state
            and time.ticks_diff(now, candidate_since) >= PIR_FILTER_MS
        ):
            stable_state = candidate_state
            if stable_state == 1:
                print("PIR: MOTION DETECTED")
                if armed:
                    if not alarm and not verification_pending:
                        start_verification()
                    else:
                        print("SYSTEM BUSY - IGNORE NEW MOTION")
                else:
                    safe_publish(TOPIC_PIR, b"MOTION")
            else:
                safe_publish(TOPIC_PIR, b"CLEAR")
                print("PIR: CLEAR")

            display_status()

        # ---------------------------------
        # KIEM TRA TIMEOUT XAC MINH AI
        # ---------------------------------
        if verification_pending:
            if time.ticks_diff(now, verification_started) >= VERIFY_TIMEOUT_MS:
                verification_pending = False
                ai_fault = True
                safe_publish(TOPIC_STATUS, b"AI_TIMEOUT")
                print("AI VERIFICATION TIMEOUT")
                display_status()

        # ---------------------------------
        # TU TAT BAO DONG SAU 10 GIAY
        # ---------------------------------
        if alarm:
            if time.ticks_diff(now, alarm_started) >= ALARM_DURATION_MS:
                stop_alarm()
                print("ALARM AUTO OFF - 10s")

        # ---------------------------------
        # IN LOG TRANG THAI MOI GIAY
        # ---------------------------------
        if time.ticks_diff(now, last_pir_log) >= PIR_LOG_INTERVAL_MS:
            if alarm:
                system_state = "ALARM"
            elif verification_pending:
                system_state = "VERIFYING"
            elif ai_fault:
                system_state = "AI_ERROR"
            elif armed:
                system_state = "ARMED"
            else:
                system_state = "DISARMED"

            print(
                "PIR:", pir.value(),
                "| SYSTEM:", system_state,
                "| LED:", led.value(),
                "| BUZZER:", buzzer.value(),
            )
            last_pir_log = now
            display_status()

        # ---------------------------------
        # MQTT KEEPALIVE & HEARTBEAT (30s)
        # ---------------------------------
        if time.ticks_diff(now, last_ping) >= 25000:
            try:
                client.ping()
                last_ping = now
            except Exception as err:
                print("MQTT ping failed:", err)
                connect_mqtt(is_reconnect=True)

        if time.ticks_diff(now, last_heartbeat) >= HEARTBEAT_INTERVAL_MS:
            safe_publish(TOPIC_HEARTBEAT, b"ONLINE")
            last_heartbeat = now

        time.sleep_ms(50)

except KeyboardInterrupt:
    print("STOPPING SYSTEM...")
finally:
    led.off()
    buzzer.off()
    if client is not None:
        try:
            client.publish(TOPIC_ALARM, b"OFF")
            client.publish(TOPIC_STATUS, b"OFFLINE")
            client.publish(TOPIC_HEARTBEAT, b"OFFLINE")
            client.disconnect()
        except Exception:
            pass
    show_oled_message("SYSTEM STOPPED")
    print("LED OFF / BUZZER OFF / MQTT DISCONNECTED")
