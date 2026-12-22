
import network
import time
from machine import Pin, SoftI2C
from umqtt.simple import MQTTClient
import ssd1306

# =====================================
# 1. CONFIGURATION
# =====================================

SSID = "ANH KIET"
PASSWORD = "0905674006"

BROKER = "192.168.1.7"
PORT = 1883

CLIENT_ID = b"smartai_esp32_main"

TOPIC_CMD = b"smartsecurity/system/cmd"
TOPIC_STATUS = b"smartsecurity/device/status"
TOPIC_PIR = b"smartsecurity/device/pir"
TOPIC_ALARM = b"smartsecurity/device/alarm"
TOPIC_AI_RESULT = b"smartsecurity/ai/result"

VERIFY_TIMEOUT_MS = 15000
ALARM_DURATION_MS = 10000
PIR_LOG_INTERVAL_MS = 1000
PIR_FILTER_MS = 150
PIR_WARMUP_SECONDS = 5

# =====================================
# 2. HARDWARE
# =====================================

pir = Pin(14, Pin.IN)
led = Pin(26, Pin.OUT)
buzzer = Pin(25, Pin.OUT)

i2c = SoftI2C(
    scl=Pin(21),
    sda=Pin(22),
    freq=100000
)

oled = ssd1306.SSD1306_I2C(128, 64, i2c)

led.off()
buzzer.off()

# =====================================
# 3. SYSTEM STATE
# =====================================

armed = False
alarm = False
alarm_started = 0

verification_pending = False
verification_started = 0

ai_fault = False

received_command = None
received_ai_result = None

# =====================================
# 4. OLED DISPLAY
# =====================================

def display_status():

    oled.fill(0)

    oled.text("SMART SECURITY", 0, 0)
    oled.text("----------------", 0, 12)

    if alarm:

        remaining = max(
            0,
            ALARM_DURATION_MS -
            time.ticks_diff(
                time.ticks_ms(),
                alarm_started
            )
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
# 5. WIFI CONNECTION
# =====================================

wifi = network.WLAN(network.STA_IF)
wifi.active(True)

oled.fill(0)
oled.text("CONNECTING WIFI", 0, 20)
oled.show()

if not wifi.isconnected():

    print("Connecting WiFi...")

    wifi.connect(SSID, PASSWORD)

    for i in range(25):

        if wifi.isconnected():
            break

        time.sleep(1)

if not wifi.isconnected():

    oled.fill(0)
    oled.text("WIFI FAILED!", 0, 25)
    oled.show()

    raise Exception("WIFI FAILED!")

print("WIFI OK:", wifi.ifconfig()[0])


# =====================================
# 6. MQTT CALLBACK
# =====================================

def mqtt_callback(topic, msg):

    global received_command
    global received_ai_result

    message = msg.decode().strip().upper()

    if topic == TOPIC_CMD:

        received_command = message

        print("MQTT COMMAND:", message)

    elif topic == TOPIC_AI_RESULT:

        received_ai_result = message

        print("AI RESULT:", message)


# =====================================
# 7. MQTT CONNECTION
# =====================================

client = MQTTClient(
    CLIENT_ID,
    BROKER,
    port=PORT,
    keepalive=60
)

client.set_callback(mqtt_callback)

oled.fill(0)
oled.text("CONNECTING MQTT", 0, 20)
oled.show()

print("Connecting MQTT...")

client.connect()

client.subscribe(TOPIC_CMD)
client.subscribe(TOPIC_AI_RESULT)

print("MQTT CONNECTED!")

client.publish(TOPIC_STATUS, b"ONLINE_DISARMED")
client.publish(TOPIC_ALARM, b"OFF")


# =====================================
# 8. START AI VERIFICATION
# =====================================

def start_verification():

    global verification_pending
    global verification_started
    global ai_fault
    global received_ai_result

    if not armed:
        return

    if alarm:
        return

    if verification_pending:
        return

    received_ai_result = None

    verification_pending = True
    verification_started = time.ticks_ms()
    ai_fault = False

    client.publish(TOPIC_STATUS, b"VERIFYING")
    client.publish(TOPIC_PIR, b"MOTION")

    print("PIR DETECTED - REQUEST AI CHECK")

    display_status()


# =====================================
# 9. STOP ALARM
# =====================================

def stop_alarm():

    global alarm
    global verification_pending
    global ai_fault

    alarm = False
    verification_pending = False
    ai_fault = False

    apply_outputs()

    client.publish(TOPIC_ALARM, b"OFF")

    if armed:

        client.publish(TOPIC_STATUS, b"ARMED")

    else:

        client.publish(TOPIC_STATUS, b"DISARMED")

    display_status()


# =====================================
# 10. PIR WARMUP
# =====================================

print("PIR warming up...")

for remaining in range(PIR_WARMUP_SECONDS, 0, -1):

    oled.fill(0)
    oled.text("SMART SECURITY", 0, 0)
    oled.text("PIR WARMING UP", 0, 25)
    oled.text("WAIT: {}s".format(remaining), 0, 42)
    oled.show()

    print("PIR WAIT:", remaining)

    client.check_msg()

    time.sleep(1)

stable_state = pir.value()
candidate_state = stable_state
candidate_since = time.ticks_ms()

client.publish(
    TOPIC_PIR,
    b"MOTION" if stable_state else b"CLEAR"
)

display_status()

print("================================")
print("SYSTEM READY!")
print("WAITING FOR ARM COMMAND")
print("================================")


# =====================================
# 11. MAIN LOOP
# =====================================

last_ping = time.ticks_ms()
last_pir_log = time.ticks_ms()

try:

    while True:

        client.check_msg()

        # ---------------------------------
        # PROCESS COMMAND
        # ---------------------------------

        if received_command is not None:

            command = received_command
            received_command = None

            # ARM SYSTEM

            if command == "ARM":

                armed = True

                stop_alarm()

                print("SYSTEM ARMED")

                if pir.value() == 1:

                    start_verification()

            # DISARM SYSTEM

            elif command == "DISARM":

                armed = False

                stop_alarm()

                print("SYSTEM DISARMED")

            # RESET ALARM

            elif command == "RESET":

                stop_alarm()

                print("ALARM RESET")

            else:

                print("UNKNOWN COMMAND:", command)

        # ---------------------------------
        # PROCESS AI RESULT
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

                    client.publish(
                        TOPIC_STATUS,
                        b"AI_CONFIRMED"
                    )

                    client.publish(
                        TOPIC_ALARM,
                        b"ON"
                    )

                    print("PERSON CONFIRMED")
                    print("ALARM ON - 10 SECONDS")

                elif result == "NO_PERSON":

                    verification_pending = False
                    alarm = False
                    ai_fault = False

                    apply_outputs()

                    client.publish(
                        TOPIC_STATUS,
                        b"AI_REJECTED"
                    )

                    client.publish(
                        TOPIC_ALARM,
                        b"OFF"
                    )

                    print("NO PERSON - ALARM CANCELLED")

                elif result == "AI_ERROR":

                    verification_pending = False
                    ai_fault = True

                    client.publish(
                        TOPIC_STATUS,
                        b"AI_ERROR"
                    )

                    print("AI CAMERA ERROR!")

                else:

                    print("UNKNOWN AI RESULT:", result)

                display_status()

            else:

                print("IGNORED STALE AI RESULT:", result)

        # ---------------------------------
        # PIR FILTER
        # ---------------------------------

        now = time.ticks_ms()

        current_state = pir.value()

        if current_state != candidate_state:

            candidate_state = current_state
            candidate_since = now

        elif (
            candidate_state != stable_state
            and time.ticks_diff(
                now,
                candidate_since
            ) >= PIR_FILTER_MS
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

                    client.publish(
                        TOPIC_PIR,
                        b"MOTION"
                    )

            else:

                client.publish(
                    TOPIC_PIR,
                    b"CLEAR"
                )

                print("PIR: CLEAR")

            display_status()

        # ---------------------------------
        # AI VERIFICATION TIMEOUT
        # ---------------------------------

        if verification_pending:

            if time.ticks_diff(
                now,
                verification_started
            ) >= VERIFY_TIMEOUT_MS:

                verification_pending = False
                ai_fault = True

                client.publish(
                    TOPIC_STATUS,
                    b"AI_TIMEOUT"
                )

                print("AI VERIFICATION TIMEOUT")

                display_status()

        # ---------------------------------
        # AUTO STOP ALARM AFTER 10 SECONDS
        # ---------------------------------

        if alarm:

            if time.ticks_diff(
                now,
                alarm_started
            ) >= ALARM_DURATION_MS:

                stop_alarm()

                print("ALARM AUTO OFF - 10s")
                print("SYSTEM CONTINUES MONITORING")

        # ---------------------------------
        # TERMINAL LOG EVERY SECOND
        # ---------------------------------

        if time.ticks_diff(
            now,
            last_pir_log
        ) >= PIR_LOG_INTERVAL_MS:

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
                "| BUZZER:", buzzer.value()
            )

            last_pir_log = now

            display_status()

        # ---------------------------------
        # MQTT KEEPALIVE
        # ---------------------------------

        if time.ticks_diff(
            now,
            last_ping
        ) >= 25000:

            client.ping()

            last_ping = now

        time.sleep_ms(50)

except KeyboardInterrupt:

    print("STOPPING SYSTEM...")

except Exception as error:

    print("SYSTEM ERROR:", error)

finally:

    led.off()
    buzzer.off()

    try:

        client.publish(TOPIC_ALARM, b"OFF")
        client.publish(TOPIC_STATUS, b"OFFLINE")
        client.disconnect()

    except Exception:

        pass

    oled.fill(0)
    oled.text("SYSTEM STOPPED", 0, 25)
    oled.show()

    print("LED OFF")
    print("BUZZER OFF")
    print("MQTT DISCONNECTED")
