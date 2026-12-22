
import network
import time
from umqtt.simple import MQTTClient

# WIFI
SSID = "ANH KIET"
PASSWORD = "0905674006"

# MQTT BROKER
BROKER = "192.168.1.7"
PORT = 1883

CLIENT_ID = b"smartai_esp32_01"

TOPIC_STATUS = b"smartsecurity/test/esp32/status"
TOPIC_COMMAND = b"smartsecurity/test/esp32/command"

# 1. CONNECT WIFI
wifi = network.WLAN(network.STA_IF)
wifi.active(True)

if not wifi.isconnected():
    print("Connecting WiFi...")
    wifi.connect(SSID, PASSWORD)

    for i in range(20):
        if wifi.isconnected():
            break
        time.sleep(1)

if not wifi.isconnected():
    raise Exception("WiFi connection failed!")

print("WIFI OK:", wifi.ifconfig()[0])

# 2. RECEIVE MESSAGE
def on_message(topic, msg):
    print("==========================")
    print("MQTT MESSAGE RECEIVED")
    print("Topic:", topic)
    print("Message:", msg)
    print("==========================")

# 3. CONNECT MQTT
client = MQTTClient(
    CLIENT_ID,
    BROKER,
    port=PORT,
    keepalive=60
)

client.set_callback(on_message)

print("Connecting MQTT...")

client.connect()

print("ESP32 MQTT CONNECTED!")

# 4. SUBSCRIBE
client.subscribe(TOPIC_COMMAND)

print("SUBSCRIBE OK!")

# 5. PUBLISH
client.publish(
    TOPIC_STATUS,
    b"ESP32_CONNECTED"
)

print("PUBLISH OK!")

# 6. LISTEN
try:
    while True:
        client.check_msg()
        time.sleep_ms(200)

except KeyboardInterrupt:
    print("Stopping MQTT...")

finally:
    client.disconnect()
    print("MQTT DISCONNECTED")
