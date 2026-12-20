"""A'zolar uchun: guruhga kirish, ro'yxatdan o'tish, uzr, qoidalar, reyting, qo'llanma."""
import logging
import re
from datetime import timedelta

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import ChatMemberUpdatedFilter, Command, CommandObject, IS_MEMBER, IS_NOT_MEMBER
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import queries
import rating
import rules
from loader import bot
from utils import (
    FULL_PERMISSIONS, MUTE_PERMISSIONS, esc, fmt_dt, is_admin, mention, now_uz, safe_send, short,
)

router = Router(name="members")
logger = logging.getLogger(__name__)


# ==========================================================
# Guruhga kirish: qoidalarni qabul qilmaguncha yozish cheklanadi
# ==========================================================
@router.chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_user_join(event: types.ChatMemberUpdated):
    group_id = db.group_id()
    if not group_id or event.chat.id != group_id:
        return
    user = event.new_chat_member.user
    if user.is_bot or is_admin(user.id):
        return

    try:
        await bot.restrict_chat_member(chat_id=group_id, user_id=user.id, permissions=MUTE_PERMISSIONS)
    except Exception as e:
        logger.warning(f"Yangi a'zoni cheklashda xatolik ({user.id}): {e}")

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Qoidalarga roziman va topshiriqlarni bajaraman",
            callback_data=f"accept_rules:{user.id}",
        )
    ]])
    await safe_send(
        group_id,
        f"Xush kelibsiz, <b>{mention(user.username, user.full_name)}</b>!\n\n"
        f"📌 <b>MC Club ichki qoidalari:</b>\n{rules.rules_text()}\n\n"
        "Guruhda yozish huquqini olish uchun quyidagi tugmani bosing:",
        kb,
    )


@router.chat_member(ChatMemberUpdatedFilter(IS_MEMBER >> IS_NOT_MEMBER))
async def on_user_left(event: types.ChatMemberUpdated):
    """Guruhdan chiqib ketgan a'zoga jarima yozilmasligi uchun nofaol qilamiz."""
    if event.chat.id != db.group_id():
        return
    await db.execute("UPDATE users SET is_active = FALSE WHERE user_id = $1", event.new_chat_member.user.id)


@router.callback_query(F.data.startswith("accept_rules:"))
async def accept_rules_callback(call: types.CallbackQuery):
    target_user_id = int(call.data.split(":")[1])
    if call.from_user.id != target_user_id:
        return await call.answer("❌ Bu tugma faqat yangi qo'shilgan a'zo uchun!", show_alert=True)

    user = call.from_user
    group_id = db.group_id()
    try:
        await bot.restrict_chat_member(chat_id=group_id, user_id=user.id, permissions=FULL_PERMISSIONS)
    except Exception as e:
        logger.warning(f"Cheklovni olishda xatolik ({user.id}): {e}")

    await db.upsert_user(user, activate=True)
    try:
        await call.message.edit_text(
            f"✅ <b>{esc(user.full_name)}</b> qoidalarni qabul qildi va ro'yxatga olindi. Omad!"
        )
    except TelegramBadRequest:
        pass
    await call.answer()


@router.message(Command("reg"))
async def manual_register(message: types.Message):
    user = message.from_user
    if not user or user.is_bot:
        return
    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await message.reply("🚫 Siz guruhdan chiqarilgansiz. Qaytish uchun admin bilan bog'laning.")
    await db.upsert_user(user, activate=True)
    await message.reply("✅ Siz MC Club nazorat bazasiga muvaffaqiyatli ro'yxatga olindingiz!")


# ==========================================================
# Sababli kechikish: /uzr [vazifa raqami] sabab
# ==========================================================
@router.message(Command("uzr"))
async def request_excuse(message: types.Message, command: CommandObject):
    user = message.from_user
    args = (command.args or "").strip()
    match = re.match(r"^(\d+)\s+(.+)$", args, re.DOTALL)
    task_no, reason = (int(match.group(1)), match.group(2).strip()) if match else (None, args)

    task, error = await queries.pick_open_task(task_no, example="/uzr {id} sabab")
    if error:
        return await message.reply(error)

    if now_uz() > task["deadline"] - timedelta(hours=12):
        return await message.reply(
            "❌ Uzr so'rash muddati o'tgan! Qoidaga ko'ra dedlayndan kamida 12 soat oldin yozish kerak."
        )
    if not reason:
        return await message.reply(
            "✍️ Iltimos, sababini ham qo'shib yozing.\n"
            "Namuna: <code>/uzr Kompyuterim buzilib qoldi</code>"
        )
    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await message.reply("🚫 Siz guruhdan chiqarilgansiz. Qaytish uchun admin bilan bog'laning.")

    task_id = task["id"]
    await db.upsert_user(user)
    await db.execute(
        """
        INSERT INTO excuses (user_id, task_id, reason, status) VALUES ($1, $2, $3, 'pending')
        ON CONFLICT (user_id, task_id) DO UPDATE SET reason = EXCLUDED.reason, status = 'pending'
        """,
        user.id, task_id, reason,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Qabul qilish", callback_data=f"exc_ok:{task_id}:{user.id}"),
        InlineKeyboardButton(text="❌ Rad etish", callback_data=f"exc_no:{task_id}:{user.id}"),
    ]])
    await safe_send(
        config.OWNER_ID,
        f"🙏 <b>Sababli kechikish so'rovi (#{task_id}-vazifa)</b>\n"
        f"👤 A'zo: {esc(user.full_name)} (@{esc(user.username or 'yoq')})\n"
        f"💬 Sabab: <i>{esc(reason)}</i>",
        kb,
    )
    await message.reply("✅ So'rovingiz adminga yuborildi. Tasdiqlansa, bu safar jarima yozilmaydi.")


@router.callback_query(F.data.startswith(("exc_ok:", "exc_no:")))
async def review_excuse(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Faqat adminlar tasdiqlay oladi!", show_alert=True)

    action, task_id_str, user_id_str = call.data.split(":")
    task_id, user_id = int(task_id_str), int(user_id_str)
    status = "approved" if action == "exc_ok" else "rejected"
    updated = await db.fetchval(
        "UPDATE excuses SET status = $3 WHERE user_id = $1 AND task_id = $2 RETURNING 1",
        user_id, task_id, status,
    )
    if not updated:
        return await call.answer("❌ So'rov topilmadi.", show_alert=True)

    verdict = "✅ Uzr qabul qilindi" if status == "approved" else "❌ Uzr rad etildi"
    try:
        await call.message.edit_text(f"{esc(call.message.text or '')}\n\n<b>{verdict}</b>")
    except TelegramBadRequest:
        pass
    await safe_send(user_id, f"ℹ️ #{task_id}-vazifa bo'yicha uzr so'rovingiz holati: <b>{verdict}</b>")
    await call.answer("Saqlandi!")


# ==========================================================
# Qo'llanma va qoidalar
# ==========================================================
@router.message(Command("read", "doc"))
async def quick_doc_reply(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("ℹ️ Bu buyruqni savol berilgan xabarga <b>reply</b> qilib yozing.")

    task = await queries.latest_open_task()
    doc_url = (task["doc_url"] if task else None) or db.get_setting("default_doc", "Qo'llanma linki hali kiritilmagan")
    await message.reply_to_message.reply(
        "📖 Bu savolning javobi qo'llanmada bor. Avval qo'llanmani diqqat bilan o'qib chiqing:\n"
        f"👉 {esc(doc_url)}"
    )
    try:
        await message.delete()
    except Exception:
        pass


@router.message(Command("qoidalar", "shartlar", "help"))
async def send_rules_and_guide(message: types.Message):
    doc = db.get_setting("default_doc", "Kiritilmagan")
    tasks = await queries.open_tasks()
    tests = await queries.open_tests()

    lines = [
        "🤖 <b>MC Club — Qoidalar va Qo'llanma</b>\n",
        rules.rules_text(),
        "\n<b>Buyruqlar:</b>",
        "• <code>#vazifa 5</code> — vazifani topshirish (fayl bo'lsa, izohga yozing)",
        "• <code>#test 3</code> — havola orqali test natijasini topshirish",
        "• <code>/uzr sabab</code> — sababli kechikish (dedlayndan 12 soat oldin)",
        "• /reyting — joriy hafta reytingi",
        "• /reja — rejalar",
        "• /reg — ro'yxatdan o'tish",
        f"\n📚 <b>Qo'llanma:</b> {esc(doc)}",
    ]
    if tasks:
        lines.append("\n⏳ <b>Faol vazifalar:</b>")
        lines += [f"• #{t['id']} {esc(short(t['title']))} — {fmt_dt(t['deadline'])}" for t in tasks]
    if tests:
        lines.append("\n🧪 <b>Faol testlar:</b>")
        lines += [f"• #{t['id']} {esc(short(t['title']))} — {fmt_dt(t['deadline'])}" for t in tests]
    if not tasks and not tests:
        lines.append("\n⏳ Hozircha faol vazifa yoki test yo'q.")
    await safe_send(message.chat.id, "\n".join(lines))


# ==========================================================
# Reyting
# ==========================================================
@router.message(Command("reyting", "rating"))
async def cmd_rating(message: types.Message):
    text = await rating.week_text(rating.current_week_monday(), live=True)
    await safe_send(message.chat.id, text)
