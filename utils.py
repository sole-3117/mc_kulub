"""Yordamchi funksiyalar: vaqt, xavfsiz yuborish, e'lon qilish."""
import asyncio
import html
import logging
from datetime import date, datetime, timedelta

from aiogram import types
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import ChatPermissions

import config
import db
from loader import bot

logger = logging.getLogger(__name__)

DT_FORMAT = "%Y-%m-%d %H:%M"
DT_HINT = "YYYY-MM-DD HH:MM"

MONTHS = [
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
]

FULL_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)
MUTE_PERMISSIONS = ChatPermissions(can_send_messages=False)


def esc(text) -> str:
    """Foydalanuvchi matnini HTML uchun xavfsiz qiladi (Telegram faqat &lt; &gt; &amp; kerak qiladi)."""
    return html.escape(str(text), quote=False)


# ----------------------------------------------------------
# Vaqt
# ----------------------------------------------------------
def now_uz() -> datetime:
    """O'zbekiston (Asia/Tashkent) joriy vaqti, zonasiz."""
    return datetime.now(config.TZ).replace(tzinfo=None)


def parse_dt(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), DT_FORMAT)
    except (ValueError, AttributeError):
        return None


def fmt_dt(dt: datetime) -> str:
    return dt.strftime(DT_FORMAT)


def monday_of(value: datetime | date) -> date:
    d = value.date() if isinstance(value, datetime) else value
    return d - timedelta(days=d.weekday())


def week_range_text(monday: date) -> str:
    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f"{monday.day}–{sunday.day} {MONTHS[sunday.month - 1]}"
    return f"{monday.day} {MONTHS[monday.month - 1]} – {sunday.day} {MONTHS[sunday.month - 1]}"


# ----------------------------------------------------------
# Matn
# ----------------------------------------------------------
def is_admin(user_id: int) -> bool:
    return user_id == config.OWNER_ID or user_id in db.ADMINS


def mention(username: str | None, full_name: str | None) -> str:
    """@username (bor bo'lsa) yoki ism — HTML uchun xavfsiz."""
    return esc(f"@{username}" if username else (full_name or "Noma'lum"))


def short(text: str, limit: int = 40) -> str:
    first = (text or "").strip().split("\n")[0]
    return first if len(first) <= limit else first[: limit - 1] + "…"


def split_text(text: str, limit: int = 3900) -> list[str]:
    """Telegram 4096 belgidan uzun xabarni qabul qilmaydi — qatorlar bo'yicha bo'lamiz."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


# ----------------------------------------------------------
# Yuborish
# ----------------------------------------------------------
async def _send_one(chat_id, text: str, reply_markup) -> types.Message | None:
    for _ in range(3):
        try:
            return await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            logger.warning(f"Xabar yuborib bo'lmadi ({chat_id}): {e}")
            return None
        except Exception as e:
            logger.error(f"Kutilmagan xato safe_send ({chat_id}): {e}")
            return None
    return None


async def safe_send(chat_id, text: str, reply_markup=None) -> types.Message | None:
    """Xato bo'lsa ham bot yiqilmaydi. Uzun matnni bo'lib yuboradi."""
    if not chat_id:
        return None
    parts = split_text(text)
    last = None
    for i, part in enumerate(parts):
        markup = reply_markup if i == len(parts) - 1 else None
        last = await _send_one(chat_id, part, markup)
    return last


async def announce(text: str, reply_markup=None, to_channel: bool = True) -> None:
    """Guruhga (va ulangan bo'lsa kanalga) e'lon yuboradi."""
    await safe_send(db.group_id(), text, reply_markup)
    channel = db.channel_id()
    if to_channel and channel:
        await safe_send(channel, text, reply_markup)


async def notify_admins(text: str, reply_markup=None) -> None:
    for admin_id in list(db.ADMINS):
        await safe_send(admin_id, text, reply_markup)
