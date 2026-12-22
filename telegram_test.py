
import os
import json
import urllib.request
import urllib.parse
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

if not TOKEN:
    raise Exception("Khong tim thay TELEGRAM_BOT_TOKEN trong .env")

# Lay tin nhan gui den Bot
url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"

with urllib.request.urlopen(url, timeout=15) as response:
    data = json.loads(response.read().decode())

if not data.get("ok"):
    raise Exception("Telegram API error")

updates = data["result"]

if not updates:
    print("Hay mo Bot va gui /start truoc!")
    raise SystemExit

chat_ids = set()

for update in updates:
    msg = update.get("message")

    if msg:
        chat = msg["chat"]
        chat_id = str(chat["id"])

        chat_ids.add(chat_id)

        print("CHAT ID:", chat_id)
        print("CHAT TYPE:", chat["type"])

# Gui tin nhan thu
for chat_id in chat_ids:

    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": "SMART AI SECURITY\n"
                "Telegram connected successfully!"
    }).encode()

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data=payload
    )

    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode())

    print("MESSAGE SENT:", result["ok"])
