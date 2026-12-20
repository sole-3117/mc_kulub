"""Admin boshqaruv paneli: /start, /panel, sozlamalar, adminlar, statistika, chiqarilganlar."""
import logging

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import rating
import rules
from handlers import plans, tasks, tests
from loader import bot
from utils import esc, fmt_dt, is_admin, mention, now_uz, safe_send

router = Router(name="panel")
logger = logging.getLogger(__name__)

NOT_STARTED = "❌ Ulanmagan"


class SetupStates(StatesGroup):
    waiting_channel = State()
    waiting_doc = State()
    waiting_new_admin = State()
    waiting_del_admin = State()
    waiting_reset_strike = State()
    waiting_strike_rule = State()
    waiting_thresholds = State()


# ==========================================================
# Panel ko'rinishi
# ==========================================================
def panel_kb() -> InlineKeyboardMarkup:
    group_status = "✅" if db.group_id() else NOT_STARTED
    channel_status = db.channel_id() or NOT_STARTED

    def btn(text: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=text, callback_data=f"panel:{action}")

    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("📝 Vazifa e'lon qilish", "new_task"), btn("🧪 Test e'lon qilish", "new_test")],
        [btn("📅 Reja qo'shish", "new_plan"), btn("📋 Rejalar", "plans")],
        [btn("🏆 Reyting", "rating"), btn("📊 Statistika", "stats")],
        [btn("⚙️ Qoidalar sozlamasi", "rules"), btn("🚫 Chiqarilganlar", "kicked")],
        [btn(f"👥 Guruh ({group_status})", "info_group"), btn(f"📢 Kanal ({channel_status})", "set_channel")],
        [btn("📚 Asosiy qo'llanma linkini o'zgartirish", "set_doc")],
        [btn("👮 Admin qo'shish", "add_admin"), btn("🗑 Admin o'chirish", "del_admin")],
        [btn("♻️ A'zo jarimasini tozalash", "reset_strike")],
    ])


def panel_text() -> str:
    limit, weeks = rules.strike_rule()
    return (
        "⚙️ <b>MC Club Boshqaruv Paneli</b>\n\n"
        f"🔹 <b>Guruh ID:</b> <code>{db.group_id()}</code>\n"
        f"🔹 <b>Kanal:</b> <code>{esc(db.channel_id() or 'Yo`q')}</code>\n"
        f"🔹 <b>Asosiy qo'llanma:</b> {esc(db.get_setting('default_doc', 'O`rnatilmagan'))}\n"
        f"🔹 <b>Jarima qoidasi:</b> {weeks} hafta ichida {limit} ta\n"
        f"🔹 <b>Adminlar ID:</b> <code>{', '.join(str(a) for a in sorted(db.ADMINS))}</code>\n"
        f"🕒 <b>Server vaqti (UZ):</b> <code>{fmt_dt(now_uz())}</code>\n\n"
        "💡 <i>Guruhni ulash: botni guruhga admin qilib qo'shing va guruh ichida "
        "<code>/set_group</code> yozing.</i>"
    )


def rules_screen() -> tuple[str, InlineKeyboardMarkup]:
    limit, weeks = rules.strike_rule()
    alo, yaxshi, qoniqarli = rules.thresholds()
    text = (
        "⚙️ <b>Qoidalar sozlamasi</b>\n\n"
        f"⚠️ <b>Jarima:</b> {weeks} hafta ichida {limit} ta jarima — guruhdan chiqarish "
        "(faqat vazifalar uchun).\n"
        "♻️ Jarimalar har dushanba 00:00 da tozalanadi (har "
        f"{weeks} haftada).\n\n"
        f"🎚 <b>Test darajalari</b> (bot tekshiradigan testlar):\n"
        f"🌟 A'lo ≥ {alo}% · 👍 Yaxshi ≥ {yaxshi}% · 🆗 Qoniqarli ≥ {qoniqarli}%, "
        "undan past — talabga javob bermaydi."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Jarima qoidasini o'zgartirish", callback_data="panel:edit_strike")],
        [InlineKeyboardButton(text="✏️ Test chegaralarini o'zgartirish", callback_data="panel:edit_levels")],
    ])
    return text, kb


async def stats_text() -> str:
    limit, _weeks = rules.strike_rule()
    members = await db.fetchval(
        "SELECT COUNT(*) FROM users WHERE is_active AND user_id NOT IN (SELECT user_id FROM admins)"
    )
    kicked = await db.fetchval("SELECT COUNT(*) FROM users WHERE kicked_at IS NOT NULL")
    striked = await db.fetch(
        "SELECT user_id, username, full_name, strikes FROM users "
        "WHERE is_active AND strikes > 0 ORDER BY strikes DESC, full_name"
    )
    striked_text = "\n".join(
        f"• {esc(u['full_name'] or '')} (@{esc(u['username'] or 'yoq')}) — "
        f"<b>{u['strikes']}/{limit}</b> [ID: <code>{u['user_id']}</code>]"
        for u in striked
    ) or "Hozircha hech kimda jarima yo'q 🎉"
    return (
        "📊 <b>Klub statistikasi</b>\n\n"
        f"👥 Faol a'zolar: <b>{members} ta</b>\n"
        f"🚫 Chiqarilganlar (qaytish kutilmoqda): <b>{kicked} ta</b>\n\n"
        f"⚠️ <b>Jarima olganlar:</b>\n{striked_text}"
    )


# ==========================================================
# /start va /panel
# ==========================================================
@router.message(Command("start", "panel"))
async def cmd_start(message: types.Message, command: CommandObject, state: FSMContext):
    await state.clear()
    if message.chat.type != "private":
        return

    args = command.args or ""
    if args.startswith("test_") and args[5:].isdigit():  # e'londagi «Testni boshlash» tugmasi
        return await tests.begin_test(message, int(args[5:]))

    if not is_admin(message.from_user.id):
        return await message.answer(
            "🤖 <b>MC Club Nazoratchi Boti</b>\n\n"
            "• Vazifa topshirish: xabaringizga <b>#vazifa 5</b> xeshtegini qo'shib yuboring.\n"
            "• Havola orqali test: natijani <b>#test 3</b> bilan yuboring.\n"
            "• Sababli kechikish: <code>/uzr sabab</code>\n"
            "• Reyting: /reyting · Rejalar: /reja\n"
            "• Qoidalar va joriy dedlaynlar: /qoidalar"
        )
    await message.answer(panel_text(), reply_markup=panel_kb())


@router.message(Command("set_group"))
async def cmd_set_group(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    if message.chat.type not in ("group", "supergroup"):
        return await message.reply("❌ Bu buyruqni faqat guruh ichida yozing!")
    await db.set_setting("group_id", message.chat.id)
    await message.reply(
        f"✅ <b>Guruh muvaffaqiyatli ulandi!</b>\nGuruh ID: <code>{message.chat.id}</code>"
    )


# ==========================================================
# Panel tugmalari
# ==========================================================
@router.callback_query(F.data.startswith("panel:"))
async def handle_panel_callbacks(call: types.CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Ruxsat yo'q!", show_alert=True)
    action = call.data.split(":", 1)[1]
    msg = call.message

    if action in ("new_task", "new_test", "new_plan") and not db.group_id():
        return await call.answer("❌ Avval guruhni ulang (/set_group)!", show_alert=True)

    if action == "new_task":
        await tasks.begin_task_creation(msg, state)
    elif action == "new_test":
        await tests.begin_test_creation(msg, state)
    elif action == "new_plan":
        await plans.begin_plan_creation(msg, state)
    elif action == "plans":
        await plans.show_plans_admin(msg)
    elif action == "rating":
        await safe_send(msg.chat.id, await rating.week_text(rating.current_week_monday(), live=True))
    elif action == "stats":
        await safe_send(msg.chat.id, await stats_text())
    elif action == "rules":
        text, kb = rules_screen()
        await msg.answer(text, reply_markup=kb)
    elif action == "kicked":
        await show_kicked(msg)
    elif action == "info_group":
        return await call.answer(
            "Guruhni ulash uchun botni guruhga Admin qiling va guruh ichida /set_group buyrug'ini yozing!",
            show_alert=True,
        )
    elif action == "set_channel":
        await msg.answer(
            "📢 Kanal ID raqamini (masalan: <code>-100123456789</code>) yoki "
            "<code>@kanal_username</code> yuboring.\n"
            "<i>Eslatma: bot kanalda admin bo'lishi kerak! O'chirish uchun 0 yuboring.</i>"
        )
        await state.set_state(SetupStates.waiting_channel)
    elif action == "set_doc":
        await msg.answer("📚 Asosiy qo'llanma uchun yangi URL havolani yuboring:")
        await state.set_state(SetupStates.waiting_doc)
    elif action == "add_admin":
        if call.from_user.id != config.OWNER_ID:
            return await call.answer("Faqat asosiy ega (Owner) yangi admin qo'sha oladi!", show_alert=True)
        await msg.answer("👮 Yangi mentor/adminning Telegram ID raqamini yuboring:")
        await state.set_state(SetupStates.waiting_new_admin)
    elif action == "del_admin":
        if call.from_user.id != config.OWNER_ID:
            return await call.answer("Faqat asosiy ega (Owner) admin o'chira oladi!", show_alert=True)
        await msg.answer("🗑 O'chiriladigan adminning Telegram ID raqamini yuboring:")
        await state.set_state(SetupStates.waiting_del_admin)
    elif action == "reset_strike":
        await msg.answer("♻️ Jarimalari tozalanadigan a'zoning Telegram ID raqamini yuboring:")
        await state.set_state(SetupStates.waiting_reset_strike)
    elif action == "edit_strike":
        await msg.answer(
            "✏️ Ikkita son yuboring: <b>jarima soni</b> va <b>necha hafta</b>.\n"
            "Masalan: <code>3 1</code> — 1 hafta ichida 3 ta jarima olgan chiqariladi."
        )
        await state.set_state(SetupStates.waiting_strike_rule)
    elif action == "edit_levels":
        await msg.answer(
            "✏️ Uchta foiz yuboring: <b>A'lo, Yaxshi, Qoniqarli</b> chegarasi.\n"
            "Masalan: <code>90 70 50</code>"
        )
        await state.set_state(SetupStates.waiting_thresholds)
    await call.answer()


async def show_kicked(message: types.Message) -> None:
    rows = await db.fetch(
        "SELECT user_id, username, full_name, kicked_at FROM users "
        "WHERE kicked_at IS NOT NULL ORDER BY kicked_at DESC LIMIT 20"
    )
    if not rows:
        return await message.answer("🚫 Chiqarilgan a'zo yo'q.")
    lines = ["🚫 <b>Chiqarilganlar</b> (admin bilan bog'lanishi kutilmoqda)\n"]
    lines += [
        f"• {esc(r['full_name'] or '')} ({mention(r['username'], r['full_name'])}) — "
        f"{fmt_dt(r['kicked_at'])} [ID: <code>{r['user_id']}</code>]"
        for r in rows
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"↩️ Qaytarish: {(r['full_name'] or str(r['user_id']))[:30]}",
            callback_data=f"readmit:{r['user_id']}",
        )]
        for r in rows
    ])
    await safe_send(message.chat.id, "\n".join(lines), kb)


@router.callback_query(F.data.startswith("readmit:"))
async def readmit(call: types.CallbackQuery):
    """Chiqarilgan a'zoga qaytishga ruxsat: ban olinadi, jarimalar 0 bo'ladi."""
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Ruxsat yo'q!", show_alert=True)
    user_id = int(call.data.split(":", 1)[1])
    row = await db.get_user(user_id)
    if not row or not row["kicked_at"]:
        return await call.answer("Bu a'zo chiqarilganlar ro'yxatida yo'q.", show_alert=True)

    group_id = db.group_id()
    invite = None
    if group_id:
        try:
            await bot.unban_chat_member(chat_id=group_id, user_id=user_id, only_if_banned=True)
        except Exception as e:
            logger.warning(f"Banni olib bo'lmadi ({user_id}): {e}")
            return await call.answer(
                "❌ Banni olib bo'lmadi. Botga ban/unban huquqi berilganini tekshiring.", show_alert=True
            )
        try:
            link = await bot.create_chat_invite_link(chat_id=group_id, name="Qaytarish", member_limit=1)
            invite = link.invite_link
        except Exception:
            invite = None

    await db.execute("UPDATE users SET kicked_at = NULL, strikes = 0 WHERE user_id = $1", user_id)
    await safe_send(
        user_id,
        "✅ Admin sizga MC Club guruhiga qaytishga ruxsat berdi. Jarimalaringiz tozalandi."
        + (f"\n👉 Havola (bir martalik): {esc(invite)}" if invite else "\nGuruh havolasi orqali qayta qo'shilishingiz mumkin.")
        + "\nGuruhga kirgach qoidalarni qabul qilish tugmasini bosing.",
    )

    # Bosilgan tugmani ro'yxatdan olib tashlaymiz
    if call.message.reply_markup:
        remaining = [
            [b for b in row_ if b.callback_data != call.data]
            for row_ in call.message.reply_markup.inline_keyboard
        ]
        remaining = [r for r in remaining if r]
        try:
            await call.message.edit_reply_markup(
                reply_markup=InlineKeyboardMarkup(inline_keyboard=remaining) if remaining else None
            )
        except TelegramBadRequest:
            pass
    await call.message.answer(f"✅ {esc(row['full_name'] or str(user_id))} qaytishga ruxsat oldi.")
    await call.answer("Ruxsat berildi")


# ==========================================================
# Matn kiritish bosqichlari
# ==========================================================
def _numbers(text: str) -> list[int] | None:
    parts = text.replace(",", " ").split()
    return [int(p) for p in parts] if parts and all(p.isdigit() for p in parts) else None


@router.message(SetupStates.waiting_channel, F.text, ~F.text.startswith("/"))
async def save_channel(message: types.Message, state: FSMContext):
    value = message.text.strip()
    await db.set_setting("channel_id", "" if value == "0" else value)
    await state.clear()
    await message.answer("✅ Kanal sozlamasi saqlandi! /panel")


@router.message(SetupStates.waiting_doc, F.text, ~F.text.startswith("/"))
async def save_doc(message: types.Message, state: FSMContext):
    await db.set_setting("default_doc", message.text.strip())
    await state.clear()
    await message.answer("✅ Asosiy qo'llanma linki yangilandi! /panel")


@router.message(SetupStates.waiting_new_admin, F.text, ~F.text.startswith("/"))
async def save_new_admin(message: types.Message, state: FSMContext):
    if not message.text.strip().isdigit():
        return await message.answer("❌ Iltimos, faqat raqamdan iborat ID yuboring!")
    new_id = int(message.text.strip())
    await db.add_admin(new_id)
    await state.clear()
    await message.answer(f"✅ <code>{new_id}</code> adminlar ro'yxatiga qo'shildi! /panel")


@router.message(SetupStates.waiting_del_admin, F.text, ~F.text.startswith("/"))
async def delete_admin(message: types.Message, state: FSMContext):
    if not message.text.strip().isdigit():
        return await message.answer("❌ Faqat raqam yuboring!")
    del_id = int(message.text.strip())
    if del_id == config.OWNER_ID:
        return await message.answer("❌ Asosiy egani o'chirib bo'lmaydi!")
    await db.remove_admin(del_id)
    await state.clear()
    await message.answer(f"🗑 <code>{del_id}</code> adminlikdan olindi! /panel")


@router.message(SetupStates.waiting_reset_strike, F.text, ~F.text.startswith("/"))
async def reset_user_strike(message: types.Message, state: FSMContext):
    if not message.text.strip().isdigit():
        return await message.answer("❌ Faqat raqamdan iborat Telegram ID yuboring!")
    user_id = int(message.text.strip())
    row = await db.get_user(user_id)
    await state.clear()
    if not row:
        return await message.answer("❌ Bunday a'zo bazada topilmadi.")
    if row["kicked_at"]:
        return await message.answer(
            "ℹ️ Bu a'zo guruhdan chiqarilgan. Qaytarish uchun panelda «🚫 Chiqarilganlar» bo'limidan foydalaning."
        )
    await db.execute("UPDATE users SET strikes = 0 WHERE user_id = $1", user_id)
    await message.answer(f"♻️ Foydalanuvchi (<code>{user_id}</code>) jarimalari 0 qilindi! /panel")


@router.message(SetupStates.waiting_strike_rule, F.text, ~F.text.startswith("/"))
async def save_strike_rule(message: types.Message, state: FSMContext):
    nums = _numbers(message.text)
    if not nums or len(nums) != 2 or not 1 <= nums[0] <= 20 or not 1 <= nums[1] <= 12:
        return await message.answer(
            "❌ Ikkita son yuboring: jarima soni (1–20) va hafta (1–12). Masalan: <code>3 1</code>"
        )
    await db.set_setting("strike_limit", nums[0])
    await db.set_setting("strike_weeks", nums[1])
    await state.clear()
    await message.answer(f"✅ Saqlandi: {nums[1]} hafta ichida {nums[0]} ta jarima. /panel")


@router.message(SetupStates.waiting_thresholds, F.text, ~F.text.startswith("/"))
async def save_thresholds(message: types.Message, state: FSMContext):
    nums = _numbers(message.text)
    if not nums or len(nums) != 3 or not (0 < nums[2] < nums[1] < nums[0] <= 100):
        return await message.answer(
            "❌ Uchta foiz yuboring, kamayish tartibida (A'lo > Yaxshi > Qoniqarli, eng ko'pi 100). "
            "Masalan: <code>90 70 50</code>"
        )
    await db.set_setting("lvl_alo", nums[0])
    await db.set_setting("lvl_yaxshi", nums[1])
    await db.set_setting("lvl_qoniqarli", nums[2])
    await state.clear()
    await message.answer(f"✅ Saqlandi: A'lo ≥{nums[0]}%, Yaxshi ≥{nums[1]}%, Qoniqarli ≥{nums[2]}%. /panel")
