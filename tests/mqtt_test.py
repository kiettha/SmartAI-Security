
import os
from dotenv import load_dotenv
import paho.mqtt.client as mqtt

load_dotenv()

# ==================================
# MQTT CONFIGURATION
# ==================================

BROKER = os.getenv("MQTT_BROKER", "192.168.1.7")
PORT = int(os.getenv("MQTT_PORT", "1883"))

CLIENT_ID = "smartai_python_test_01"

TOPIC_STATUS = "smartsecurity/test/python/status"
TOPIC_COMMAND = "smartsecurity/test/python/command"


# ==================================
# KHI KET NOI THANH CONG
# ==================================

def on_connect(client, userdata, flags, reason_code, properties):

    print("================================")
    print("PYTHON CONNECTED TO MQTT!")
    print("Broker:", BROKER)
    print("Port:", PORT)
    print("================================")

    if reason_code.is_failure:
        print("MQTT CONNECTION FAILED!")
        return

    # Dang ky nhan lenh tu MQTTX
    client.subscribe(TOPIC_COMMAND)

    print("SUBSCRIBED:", TOPIC_COMMAND)

    # Gui tin nhan den MQTTX
    client.publish(
        TOPIC_STATUS,
        "PYTHON_CONNECTED"
    )

    print("PUBLISHED: PYTHON_CONNECTED")


# ==================================
# KHI NHAN DUOC TIN NHAN
# ==================================

def on_message(client, userdata, message):

    payload = message.payload.decode("utf-8")

    print("\n================================")
    print("MESSAGE RECEIVED!")
    print("Topic:", message.topic)
    print("Payload:", payload)
    print("================================")


# ==================================
# KHOI TAO MQTT CLIENT
# ==================================

client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id=CLIENT_ID,
    protocol=mqtt.MQTTv311
)

client.on_connect = on_connect
client.on_message = on_message


# ==================================
# KET NOI BROKER
# ==================================

print("Connecting to MQTT Broker...")

try:
    client.connect(BROKER, PORT, 60)
    client.loop_forever()

except KeyboardInterrupt:
    print("\nStopping MQTT client...")

except Exception as error:
    print("MQTT ERROR:", error)

finally:
    client.disconnect()
    print("MQTT DISCONNECTED")
