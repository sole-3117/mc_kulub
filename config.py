"""Sozlamalar: muhit o'zgaruvchilari (.env fayli yoki hosting Environment bo'limi)."""
import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
PORT = int(os.getenv("PORT", "10000"))
TZ = ZoneInfo("Asia/Tashkent")

if not BOT_TOKEN or not OWNER_ID or not DATABASE_URL:
    raise ValueError(
        "XATO: BOT_TOKEN, OWNER_ID va DATABASE_URL ko'rsatilishi shart "
        "(.env fayli yoki hostingdagi Environment Variables)!"
    )
