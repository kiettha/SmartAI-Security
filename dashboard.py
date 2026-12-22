
import tkinter as tk
from tkinter import ttk
import queue
import paho.mqtt.client as mqtt

# =====================================
# CONFIGURATION
# =====================================

BROKER = "192.168.1.7"
PORT = 1883

CLIENT_ID = "smartai_dashboard_01"

TOPIC_CMD = "smartsecurity/system/cmd"
TOPIC_STATUS = "smartsecurity/device/status"
TOPIC_PIR = "smartsecurity/device/pir"
TOPIC_ALARM = "smartsecurity/device/alarm"
TOPIC_AI = "smartsecurity/ai/result"

events = queue.Queue()
mqtt_connected = False

# =====================================
# MQTT CALLBACKS
# =====================================

def on_connect(client, userdata, flags, reason_code, properties):

    global mqtt_connected

    if reason_code.is_failure:
        events.put(("connection", "FAILED"))
        return

    mqtt_connected = True

    client.subscribe([
        (TOPIC_STATUS, 0),
        (TOPIC_PIR, 0),
        (TOPIC_ALARM, 0),
        (TOPIC_AI, 0)
    ])

    events.put(("connection", "CONNECTED"))


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):

    global mqtt_connected

    mqtt_connected = False
    events.put(("connection", "DISCONNECTED"))


def on_message(client, userdata, message):

    topic = message.topic
    payload = message.payload.decode("utf-8").strip().upper()

    events.put(("message", topic, payload))


# =====================================
# MQTT CLIENT
# =====================================

client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id=CLIENT_ID,
    protocol=mqtt.MQTTv311
)

client.on_connect = on_connect
client.on_disconnect = on_disconnect
client.on_message = on_message


# =====================================
# GUI
# =====================================

root = tk.Tk()

root.title("SMART AI SECURITY")
root.geometry("720x600")
root.minsize(600, 520)
root.configure(bg="#101827")

style = ttk.Style()
style.theme_use("clam")

style.configure(
    "TLabel",
    background="#101827",
    foreground="white",
    font=("Segoe UI", 11)
)

# Header
header = tk.Label(
    root,
    text="SMART AI SECURITY",
    font=("Segoe UI", 23, "bold"),
    fg="#38BDF8",
    bg="#101827"
)

header.pack(pady=(22, 3))

subtitle = tk.Label(
    root,
    text="INTELLIGENT HOME PROTECTION",
    font=("Segoe UI", 9),
    fg="#94A3B8",
    bg="#101827"
)

subtitle.pack()

connection_label = tk.Label(
    root,
    text="MQTT: CONNECTING...",
    font=("Segoe UI", 11, "bold"),
    fg="#FBBF24",
    bg="#101827"
)

connection_label.pack(pady=15)


# =====================================
# STATUS CARDS
# =====================================

def create_status(parent, title, value):

    frame = tk.Frame(
        parent,
        bg="#1E293B",
        padx=15,
        pady=13
    )

    label = tk.Label(
        frame,
        text=title,
        font=("Segoe UI", 10),
        fg="#94A3B8",
        bg="#1E293B"
    )

    label.pack(anchor="w")

    value_label = tk.Label(
        frame,
        text=value,
        font=("Segoe UI", 13, "bold"),
        fg="#E2E8F0",
        bg="#1E293B"
    )

    value_label.pack(anchor="w", pady=(7, 0))

    return frame, value_label


cards = tk.Frame(root, bg="#101827")
cards.pack(fill="x", padx=25, pady=5)

cards.grid_columnconfigure(0, weight=1)
cards.grid_columnconfigure(1, weight=1)

pir_frame, pir_value = create_status(
    cards, "PIR SENSOR", "WAITING"
)

camera_frame, camera_value = create_status(
    cards, "AI CAMERA", "IDLE"
)

yolo_frame, yolo_value = create_status(
    cards, "YOLO DETECTION", "WAITING"
)

alarm_frame, alarm_value = create_status(
    cards, "ALARM", "OFF"
)

pir_frame.grid(row=0, column=0, padx=5, pady=5, sticky="nsew")
camera_frame.grid(row=0, column=1, padx=5, pady=5, sticky="nsew")
yolo_frame.grid(row=1, column=0, padx=5, pady=5, sticky="nsew")
alarm_frame.grid(row=1, column=1, padx=5, pady=5, sticky="nsew")


# =====================================
# MAIN SYSTEM STATUS
# =====================================

system_label = tk.Label(
    root,
    text="SYSTEM: UNKNOWN",
    font=("Segoe UI", 16, "bold"),
    fg="#FBBF24",
    bg="#101827"
)

system_label.pack(pady=18)


# =====================================
# CONTROL BUTTONS
# =====================================

def send_command(command):

    if not mqtt_connected:

        log("MQTT chưa kết nối!")
        return

    result = client.publish(
        TOPIC_CMD,
        command,
        qos=0,
        retain=False
    )

    if result.rc == mqtt.MQTT_ERR_SUCCESS:

        log("Đã gửi lệnh: " + command)

    else:

        log("Gửi lệnh thất bại!")


button_frame = tk.Frame(root, bg="#101827")
button_frame.pack(pady=5)


def make_button(text, color, command):

    return tk.Button(
        button_frame,
        text=text,
        command=command,
        font=("Segoe UI", 11, "bold"),
        bg=color,
        fg="white",
        activebackground=color,
        activeforeground="white",
        relief="flat",
        width=13,
        height=2,
        cursor="hand2"
    )


arm_button = make_button(
    "ARM",
    "#15803D",
    lambda: send_command("ARM")
)

reset_button = make_button(
    "RESET",
    "#B45309",
    lambda: send_command("RESET")
)

disarm_button = make_button(
    "DISARM",
    "#475569",
    lambda: send_command("DISARM")
)

arm_button.grid(row=0, column=0, padx=5)
reset_button.grid(row=0, column=1, padx=5)
disarm_button.grid(row=0, column=2, padx=5)


# =====================================
# EVENT LOG
# =====================================

log_title = tk.Label(
    root,
    text="SYSTEM ACTIVITY",
    font=("Segoe UI", 11, "bold"),
    fg="#38BDF8",
    bg="#101827"
)

log_title.pack(anchor="w", padx=30, pady=(20, 5))

log_box = tk.Text(
    root,
    height=7,
    bg="#1E293B",
    fg="#CBD5E1",
    font=("Consolas", 9),
    relief="flat",
    state="disabled"
)

log_box.pack(fill="both", expand=True, padx=25, pady=(0, 20))


def log(message):

    log_box.configure(state="normal")

    log_box.insert(
        "end",
        message + "\n"
    )

    log_box.see("end")

    log_box.configure(state="disabled")


# =====================================
# PROCESS MQTT EVENTS
# =====================================

def process_events():

    while True:

        try:
            event = events.get_nowait()

        except queue.Empty:
            break

        if event[0] == "connection":

            status = event[1]

            if status == "CONNECTED":

                connection_label.config(
                    text="MQTT: CONNECTED",
                    fg="#4ADE80"
                )

                log("Connected to Mosquitto")

            else:

                connection_label.config(
                    text="MQTT: " + status,
                    fg="#F87171"
                )

                log("MQTT: " + status)

        elif event[0] == "message":

            topic = event[1]
            payload = event[2]

            log(topic.split("/")[-1] + ": " + payload)

            # DEVICE STATUS
            if topic == TOPIC_STATUS:

                if payload in ("ONLINE_DISARMED", "DISARMED"):

                    system_label.config(
                        text="SYSTEM: DISARMED",
                        fg="#94A3B8"
                    )

                    camera_value.config(text="IDLE")

                elif payload == "ARMED":

                    system_label.config(
                        text="SYSTEM: ARMED",
                        fg="#4ADE80"
                    )

                    camera_value.config(text="STANDBY")

                elif payload == "VERIFYING":

                    camera_value.config(text="VERIFYING...")

                elif payload == "AI_CONFIRMED":

                    system_label.config(
                        text="SYSTEM: PERSON DETECTED",
                        fg="#F87171"
                    )

                elif payload == "AI_REJECTED":

                    system_label.config(
                        text="SYSTEM: NO PERSON",
                        fg="#4ADE80"
                    )

                    camera_value.config(text="IDLE")

                elif payload in ("AI_ERROR", "AI_TIMEOUT"):

                    camera_value.config(text="ERROR")

                    system_label.config(
                        text="SYSTEM: AI ERROR",
                        fg="#FBBF24"
                    )

            # PIR
            elif topic == TOPIC_PIR:

                if payload == "MOTION":

                    pir_value.config(
                        text="MOTION DETECTED",
                        fg="#FBBF24"
                    )

                elif payload == "CLEAR":

                    pir_value.config(
                        text="CLEAR",
                        fg="#4ADE80"
                    )

            # ALARM
            elif topic == TOPIC_ALARM:

                if payload == "ON":

                    alarm_value.config(
                        text="ACTIVE",
                        fg="#F87171"
                    )

                elif payload in ("OFF", "RESET"):

                    alarm_value.config(
                        text="OFF",
                        fg="#4ADE80"
                    )

            # AI RESULT
            elif topic == TOPIC_AI:

                if payload == "PERSON":

                    yolo_value.config(
                        text="PERSON DETECTED",
                        fg="#F87171"
                    )

                elif payload == "NO_PERSON":

                    yolo_value.config(
                        text="NO PERSON",
                        fg="#4ADE80"
                    )

                elif payload == "AI_ERROR":

                    yolo_value.config(
                        text="AI ERROR",
                        fg="#FBBF24"
                    )

    root.after(100, process_events)


# =====================================
# START / CLOSE
# =====================================

def close_app():

    try:
        client.loop_stop()
        client.disconnect()

    except:
        pass

    root.destroy()


root.protocol("WM_DELETE_WINDOW", close_app)

root.after(100, process_events)

try:

    client.connect(
        BROKER,
        PORT,
        keepalive=60
    )

    client.loop_start()

    log("Connecting to MQTT Broker...")

except Exception as error:

    connection_label.config(
        text="MQTT: CONNECTION ERROR",
        fg="#F87171"
    )

    log("ERROR: " + str(error))

root.mainloop()
