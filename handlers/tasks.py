"""Vazifalar: e'lon qilish, topshirish (#vazifa), mentor baholashi.

Oqim: admin vazifa e'lon qiladi -> a'zo `#vazifa` bilan topshiradi -> mentor daraja beradi
(A'lo / Yaxshi / Qoniqarli / Qayta ishlang) -> dedlaynda topshirmaganlarga jarima (jobs.py).
"""
import logging
import re

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import jobs
import queries
import rules
from utils import DT_HINT, announce, esc, fmt_dt, is_admin, now_uz, parse_dt, safe_send

router = Router(name="tasks")
logger = logging.getLogger(__name__)

# "#vazifa" yoki "#vazifa 5" / "#vazifa5" (raqam — qaysi vazifa ekanini bildiradi)
TASK_TAG = re.compile(r"#vazifa(?![A-Za-z_])\s*(\d+)?", re.IGNORECASE)


class TaskCreation(StatesGroup):
    waiting_for_title = State()
    waiting_for_doc = State()
    waiting_for_deadline = State()


def review_keyboard(prefix: str, item_id: int, user_id: int) -> InlineKeyboardMarkup:
    """Mentor tugmalari: darajalar + qayta ishlash. prefix: 'sub' (vazifa) yoki 'tst' (test)."""
    def btn(text: str, verdict: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=text, callback_data=f"{prefix}:{item_id}:{user_id}:{verdict}")

    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("🌟 A'lo", "alo"), btn("👍 Yaxshi", "yaxshi")],
        [btn("🆗 Qoniqarli", "qoniqarli"), btn("❌ Qayta ishlang", "no")],
    ])


# ==========================================================
# Yangi vazifa e'lon qilish
# ==========================================================
async def begin_task_creation(message: types.Message, state: FSMContext) -> None:
    await message.answer("📝 Yangi vazifa matni va shartini yuboring:")
    await state.set_state(TaskCreation.waiting_for_title)


@router.message(Command("new_task"))
async def cmd_new_task(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        return await message.reply("ℹ️ Bu buyruqni botning shaxsiy chatida yozing.")
    if not db.group_id():
        return await message.answer(
            "❌ Avval guruh ichida <code>/set_group</code> buyrug'ini yozib guruhni ulang!"
        )
    await begin_task_creation(message, state)


@router.message(TaskCreation.waiting_for_title, F.text, ~F.text.startswith("/"))
async def process_title(message: types.Message, state: FSMContext):
    await state.update_data(title=message.text.strip())
    await message.answer("🔗 Qo'llanma (doc) uchun havolani yuboring:")
    await state.set_state(TaskCreation.waiting_for_doc)


@router.message(TaskCreation.waiting_for_doc, F.text, ~F.text.startswith("/"))
async def process_doc(message: types.Message, state: FSMContext):
    await state.update_data(doc_url=message.text.strip())
    await message.answer(
        "⏰ Dedlayn vaqtini kiriting (O'zbekiston vaqti bilan).\n"
        f"Hozirgi vaqt: <code>{fmt_dt(now_uz())}</code>\n"
        f"Format: <code>{DT_HINT}</code>"
    )
    await state.set_state(TaskCreation.waiting_for_deadline)


@router.message(TaskCreation.waiting_for_deadline, F.text, ~F.text.startswith("/"))
async def process_deadline(message: types.Message, state: FSMContext):
    deadline = parse_dt(message.text)
    if not deadline:
        return await message.answer(f"❌ Format xato! Namuna: <code>{fmt_dt(now_uz())}</code>")
    if deadline <= now_uz():
        return await message.answer("❌ Dedlayn vaqti hozirgi vaqtdan keyin bo'lishi kerak!")

    data = await state.get_data()
    task_id = await db.fetchval(
        "INSERT INTO tasks (title, doc_url, deadline) VALUES ($1, $2, $3) RETURNING id",
        data["title"], data["doc_url"], deadline,
    )
    jobs.schedule_task(task_id, deadline)

    await announce(
        f"📢 <b>YANGI VAZIFA (#{task_id})</b>\n\n"
        f"📋 <b>Vazifa:</b> {esc(data['title'])}\n"
        f"📚 <b>Qo'llanma:</b> {esc(data['doc_url'])}\n"
        f"⏳ <b>Dedlayn:</b> {fmt_dt(deadline)}\n\n"
        "📤 <i>Topshirish uchun vazifangizni (GitHub link, fayl yoki skrinshot) "
        f"<b>#vazifa {task_id}</b> xeshtegi bilan guruhga yoki botning o'ziga yuboring.</i>"
    )
    await message.answer(f"✅ #{task_id}-vazifa e'lon qilindi va dedlayn taymeri o'rnatildi!")
    await state.clear()


# ==========================================================
# Topshirish (#vazifa)
# ==========================================================
def is_task_submission(message: types.Message) -> bool:
    return bool(TASK_TAG.search(message.text or message.caption or ""))


@router.message(StateFilter(None), is_task_submission)
async def handle_submission(message: types.Message):
    user = message.from_user
    if not user or user.is_bot:
        return
    in_group = message.chat.id == db.group_id()
    if message.chat.type != "private" and not in_group:
        return

    match = TASK_TAG.search(message.text or message.caption or "")
    task, error = await queries.pick_open_task(int(match.group(1)) if match.group(1) else None)
    if error:
        return await message.reply(error)

    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await message.reply(
            "🚫 Siz guruhdan chiqarilgansiz. Qaytish uchun admin bilan bog'laning."
        )
    await db.upsert_user(user)

    task_id = task["id"]
    existing = await db.fetchrow(
        "SELECT status FROM submissions WHERE user_id = $1 AND task_id = $2", user.id, task_id
    )
    if existing and existing["status"] == "approved":
        return await message.reply(f"✅ #{task_id}-vazifangiz allaqachon qabul qilingan.")

    # Qayta ishlangach qayta topshirilsa vaqt yangilanadi; tekshiruvda turgan bo'lsa birinchi vaqt qoladi
    await db.execute(
        """
        INSERT INTO submissions (user_id, task_id, status, submitted_at)
        VALUES ($1, $2, 'pending', $3)
        ON CONFLICT (user_id, task_id) DO UPDATE SET
            submitted_at = CASE WHEN submissions.status = 'rejected'
                                THEN EXCLUDED.submitted_at ELSE submissions.submitted_at END,
            status = 'pending', level = NULL
        """,
        user.id, task_id, now_uz(),
    )

    kb = review_keyboard("sub", task_id, user.id)
    name = esc(user.full_name)
    if in_group:
        await message.reply(
            f"📥 <b>{name}</b> #{task_id}-vazifani tekshiruvga yubordi.\n"
            "Mentorlar baholashi kutilmoqda:",
            reply_markup=kb,
        )
    else:
        try:
            await message.forward(chat_id=config.OWNER_ID)
        except Exception:
            pass
        await safe_send(
            config.OWNER_ID,
            f"📥 <b>{name}</b> (@{esc(user.username or 'yoq')}) #{task_id}-vazifani bot orqali yubordi:",
            kb,
        )
        await message.reply("✅ Vazifangiz mentorlarga yuborildi. Tekshiruv natijasini kuting!")


# ==========================================================
# Mentor baholashi
# ==========================================================
@router.callback_query(F.data.startswith("sub:"))
async def review_submission(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Faqat mentorlar vazifani baholay oladi!", show_alert=True)

    _, task_id_str, user_id_str, verdict = call.data.split(":")
    task_id, user_id = int(task_id_str), int(user_id_str)
    if verdict == "no":
        status, level = "rejected", None
    elif verdict in rules.POINTS:
        status, level = "approved", verdict
    else:
        return await call.answer("❌ Noma'lum tugma", show_alert=True)

    updated = await db.fetchval(
        "UPDATE submissions SET status = $3, level = $4 WHERE user_id = $1 AND task_id = $2 RETURNING 1",
        user_id, task_id, status, level,
    )
    if not updated:
        return await call.answer("❌ Topshiriq topilmadi.", show_alert=True)

    mentor = esc(call.from_user.full_name)
    base = esc(call.message.text or call.message.caption or "Vazifa")
    if status == "approved":
        result = f"✅ <b>Qabul qilindi: {rules.level_label(level)}</b> (Mentor: {mentor})"
        await safe_send(
            user_id,
            f"🎉 #{task_id}-vazifangiz <b>qabul qilindi</b>: {rules.level_label(level)}",
        )
    else:
        result = f"❌ <b>Qaytarildi: qayta ishlang!</b> (Mentor: {mentor})"
        await safe_send(
            user_id,
            f"⚠️ #{task_id}-vazifangiz <b>qaytarildi</b>. Xatolarni tuzatib qayta yuboring "
            f"(<b>#vazifa {task_id}</b>)!",
        )

    try:
        await call.message.edit_text(f"{base}\n\n{result}")
    except TelegramBadRequest:
        pass
    await call.answer("Baholandi!")
