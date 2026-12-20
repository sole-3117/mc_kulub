"""Rejalashtirish: reja e'lon qilish va eslatmalar (1 kun va 1 soat oldin)."""
import logging

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import db
import jobs
import queries
from utils import DT_HINT, announce, esc, fmt_dt, is_admin, now_uz, parse_dt, safe_send

router = Router(name="plans")
logger = logging.getLogger(__name__)


class PlanCreation(StatesGroup):
    waiting_title = State()
    waiting_when = State()


def kind_label(kind: str) -> str:
    return jobs.PLAN_KINDS.get(kind, kind)


def plans_text(plans) -> str:
    if not plans:
        return "📅 Hozircha rejalashtirilgan ish yo'q."
    lines = ["📅 <b>Rejalar</b>\n"]
    for p in plans:
        lines.append(f"• {fmt_dt(p['starts_at'])} — {kind_label(p['kind'])}: {esc(p['title'])}")
    return "\n".join(lines)


# ==========================================================
# Reja qo'shish (admin)
# ==========================================================
async def begin_plan_creation(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📝 Vazifa", callback_data="pkind:vazifa"),
        InlineKeyboardButton(text="🧪 Test", callback_data="pkind:test"),
        InlineKeyboardButton(text="📌 Boshqa", callback_data="pkind:boshqa"),
    ]])
    await message.answer("📅 Reja turini tanlang:", reply_markup=kb)


@router.message(Command("new_plan"))
async def cmd_new_plan(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        return await message.reply("ℹ️ Bu buyruqni botning shaxsiy chatida yozing.")
    if not db.group_id():
        return await message.answer(
            "❌ Avval guruh ichida <code>/set_group</code> buyrug'ini yozib guruhni ulang!"
        )
    await begin_plan_creation(message, state)


@router.callback_query(F.data.startswith("pkind:"))
async def choose_kind(call: types.CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Ruxsat yo'q!", show_alert=True)
    kind = call.data.split(":", 1)[1]
    if kind not in jobs.PLAN_KINDS:
        return await call.answer()
    await state.update_data(kind=kind)
    await state.set_state(PlanCreation.waiting_title)
    await call.message.answer(f"{kind_label(kind)} — nima haqida? Qisqa nom yoki matn yuboring:")
    await call.answer()


@router.message(PlanCreation.waiting_title, F.text, ~F.text.startswith("/"))
async def process_title(message: types.Message, state: FSMContext):
    await state.update_data(title=message.text.strip())
    await state.set_state(PlanCreation.waiting_when)
    await message.answer(
        "🕒 Qachon bo'ladi? (O'zbekiston vaqti bilan)\n"
        f"Hozirgi vaqt: <code>{fmt_dt(now_uz())}</code>\n"
        f"Format: <code>{DT_HINT}</code>"
    )


@router.message(PlanCreation.waiting_when, F.text, ~F.text.startswith("/"))
async def process_when(message: types.Message, state: FSMContext):
    starts_at = parse_dt(message.text)
    if not starts_at:
        return await message.answer(f"❌ Format xato! Namuna: <code>{fmt_dt(now_uz())}</code>")
    if starts_at <= now_uz():
        return await message.answer("❌ Vaqt hozirgidan keyin bo'lishi kerak!")

    data = await state.get_data()
    plan_id = await db.fetchval(
        "INSERT INTO plans (kind, title, starts_at) VALUES ($1, $2, $3) RETURNING id",
        data["kind"], data["title"], starts_at,
    )
    jobs.schedule_plan(plan_id, starts_at)

    await announce(
        "📅 <b>YANGI REJA</b>\n\n"
        f"{kind_label(data['kind'])}: {esc(data['title'])}\n"
        f"🕒 {fmt_dt(starts_at)}\n\n"
        "🔔 1 kun va 1 soat oldin eslatib turaman.\n"
        "📌 Rejaga kiritilgan ishlar bajarilishi shart."
    )
    await message.answer(f"✅ Reja #{plan_id} saqlandi va e'lon qilindi!")
    await state.clear()


# ==========================================================
# Rejalarni ko'rish
# ==========================================================
@router.message(Command("reja", "rejalar"))
async def cmd_plans(message: types.Message):
    await safe_send(message.chat.id, plans_text(await queries.upcoming_plans()))


async def show_plans_admin(message: types.Message) -> None:
    """Admin uchun: rejalar ro'yxati va o'chirish tugmalari."""
    plans = await queries.upcoming_plans()
    kb = None
    if plans:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=f"🗑 #{p['id']} {fmt_dt(p['starts_at'])}", callback_data=f"plan_del:{p['id']}"
            )]
            for p in plans
        ])
    await safe_send(message.chat.id, plans_text(plans), kb)


@router.callback_query(F.data.startswith("plan_del:"))
async def delete_plan(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Ruxsat yo'q!", show_alert=True)
    plan_id = int(call.data.split(":", 1)[1])
    await db.execute("DELETE FROM plans WHERE id = $1", plan_id)
    jobs.unschedule_plan(plan_id)
    markup = call.message.reply_markup
    rows = [
        [b for b in row if b.callback_data != call.data]
        for row in (markup.inline_keyboard if markup else [])
    ]
    rows = [r for r in rows if r]
    try:
        await call.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        )
    except Exception:
        pass
    await call.answer(f"🗑 Reja #{plan_id} o'chirildi")
