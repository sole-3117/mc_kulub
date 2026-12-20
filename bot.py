import asyncio
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    filename="bot.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("mc_club_v2")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "mc_club.db")
PORT = int(os.getenv("PORT", "10000"))
TZ = ZoneInfo("Asia/Tashkent")

GRADE_POINTS = {
    "alo": 100,
    "yaxshi": 75,
    "qoniqarli": 50,
    "talabga_javob_bermaydi": 0,
}

GRADE_LABELS = {
    "alo": "A'lo",
    "yaxshi": "Yaxshi",
    "qoniqarli": "Qoniqarli",
    "talabga_javob_bermaydi": "Talabga javob bermaydi",
}


def now_tz() -> datetime:
    return datetime.now(TZ)


def current_week_key(dt: datetime | None = None) -> str:
    d = dt or now_tz()
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            strikes INTEGER NOT NULL DEFAULT 0,
            is_banned INTEGER NOT NULL DEFAULT 0,
            joined_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            group_id INTEGER,
            channel_id INTEGER,
            guide_url TEXT DEFAULT '',
            weekly_strike_limit INTEGER NOT NULL DEFAULT 3,
            auto_weekly_reset INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    cur.execute("INSERT OR IGNORE INTO settings (id) VALUES (1)")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY
        )
        """
    )
    if OWNER_ID:
        cur.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (OWNER_ID,))

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS strike_archives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            strikes_count INTEGER NOT NULL,
            reset_mode TEXT NOT NULL,
            reset_by INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            kind TEXT NOT NULL, -- 'task' | 'test' | 'event'
            external_url TEXT DEFAULT '',
            deadline_at TEXT NOT NULL,
            notified_24h INTEGER NOT NULL DEFAULT 0,
            notified_2h INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS task_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER,
            user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
            grade TEXT,
            reviewed_by INTEGER,
            submitted_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'internal', -- 'internal' | 'external'
            external_url TEXT DEFAULT '',
            questions_json TEXT NOT NULL DEFAULT '[]',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS test_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            score INTEGER NOT NULL,
            total INTEGER NOT NULL,
            grade TEXT NOT NULL,
            submitted_at TEXT NOT NULL,
            UNIQUE(test_id, user_id)
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS weekly_results (
            week_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            source_kind TEXT NOT NULL, -- 'task' | 'test'
            grade TEXT NOT NULL,
            score INTEGER NOT NULL,
            submitted_at TEXT NOT NULL,
            PRIMARY KEY (week_key, user_id, source_kind)
        )
        """
    )

    # Mavjud v1 users jadvalida ustunlar bo'lmasa qo'shish
    existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(users)").fetchall()}
    if "strikes" not in existing_cols:
        cur.execute("ALTER TABLE users ADD COLUMN strikes INTEGER NOT NULL DEFAULT 0")
    if "is_banned" not in existing_cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0")

    conn.commit()
    conn.close()


def is_admin(user_id: int) -> bool:
    if user_id == OWNER_ID:
        return True
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    return row is not None


def get_settings() -> sqlite3.Row:
    conn = get_conn()
    row = conn.execute("SELECT * FROM settings WHERE id = 1").fetchone()
    conn.close()
    return row


def upsert_user(user_id: int, username: str | None, full_name: str) -> None:
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO users (user_id, username, full_name, strikes, is_banned, joined_at)
        VALUES (?, ?, ?, 0, 0, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            username = excluded.username,
            full_name = excluded.full_name
        """,
        (user_id, username or "", full_name, now_tz().isoformat()),
    )
    conn.commit()
    conn.close()


def archive_and_reset_strikes(
    reset_mode: str,
    reset_by: int | None = None,
    target_user_id: int | None = None,
) -> int:
    week_key = current_week_key()
    now_iso = now_tz().isoformat()
    conn = get_conn()
    cur = conn.cursor()

    if target_user_id is not None:
        rows = cur.execute(
            "SELECT user_id, strikes FROM users WHERE user_id = ?",
            (target_user_id,),
        ).fetchall()
    else:
        rows = cur.execute(
            "SELECT user_id, strikes FROM users WHERE strikes > 0"
        ).fetchall()

    count = 0
    for r in rows:
        cur.execute(
            """
            INSERT INTO strike_archives (week_key, user_id, strikes_count, reset_mode, reset_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (week_key, r["user_id"], r["strikes"], reset_mode, reset_by, now_iso),
        )
        count += 1

    if target_user_id is not None:
        cur.execute("UPDATE users SET strikes = 0 WHERE user_id = ?", (target_user_id,))
    else:
        cur.execute("UPDATE users SET strikes = 0")

    conn.commit()
    conn.close()
    return count


def record_weekly_result(user_id: int, source_kind: str, grade: str, score: int) -> None:
    week_key = current_week_key()
    now_iso = now_tz().isoformat()
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO weekly_results (week_key, user_id, source_kind, grade, score, submitted_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(week_key, user_id, source_kind) DO UPDATE SET
            grade = CASE WHEN excluded.score >= weekly_results.score THEN excluded.grade ELSE weekly_results.grade END,
            score = MAX(weekly_results.score, excluded.score),
            submitted_at = CASE WHEN excluded.score > weekly_results.score THEN excluded.submitted_at ELSE weekly_results.submitted_at END
        """,
        (week_key, user_id, source_kind, grade, score, now_iso),
    )
    conn.commit()
    conn.close()


def get_weekly_leaderboard(week_key: str, limit: int = 10) -> list[sqlite3.Row]:
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT
            wr.user_id,
            COALESCE(u.full_name, CAST(wr.user_id AS TEXT)) AS full_name,
            COALESCE(u.username, '') AS username,
            SUM(wr.score) AS total_score,
            MIN(wr.submitted_at) AS first_submit,
            MAX(wr.grade) AS top_grade
        FROM weekly_results wr
        LEFT JOIN users u ON u.user_id = wr.user_id
        WHERE wr.week_key = ?
        GROUP BY wr.user_id
        ORDER BY total_score DESC, first_submit ASC
        LIMIT ?
        """,
        (week_key, limit),
    ).fetchall()
    conn.close()
    return rows


def score_to_grade(percent: float) -> str:
    if percent >= 85:
        return "alo"
    if percent >= 65:
        return "yaxshi"
    if percent >= 40:
        return "qoniqarli"
    return "talabga_javob_bermaydi"


# FSM States
class AdminStates(StatesGroup):
    waiting_strike_limit = State()
    waiting_clear_user_id = State()
    waiting_unban_user_id = State()
    waiting_plan_title = State()
    waiting_plan_kind = State()
    waiting_plan_deadline = State()
    waiting_plan_url = State()
    waiting_test_title = State()
    waiting_test_url = State()
    waiting_test_questions = State()


class TestStates(StatesGroup):
    taking_test = State()


router = Router()


def main_menu_kb(admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📝 Vazifalar"), KeyboardButton(text="✅ Testlar")],
        [KeyboardButton(text="📅 Reja"), KeyboardButton(text="🏆 Reyting")],
        [KeyboardButton(text="📌 Mening holatim")],
    ]
    if admin:
        rows.append([KeyboardButton(text="🛠 Admin panel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_panel_kb(settings: sqlite3.Row) -> InlineKeyboardMarkup:
    limit = settings["weekly_strike_limit"]
    auto_state = "ON" if settings["auto_weekly_reset"] else "OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"⚙️ Strike limiti: {limit}/hafta", callback_data="adm:limit")],
            [
                InlineKeyboardButton(text="🧹 Barcha jarimani tozalash", callback_data="adm:clear_all"),
                InlineKeyboardButton(text="🎯 1 user jarimasi", callback_data="adm:clear_user"),
            ],
            [InlineKeyboardButton(text="♻️ Guruhga qaytarish (Unban)", callback_data="adm:unban")],
            [InlineKeyboardButton(text="➕ Reja qo'shish", callback_data="adm:add_plan")],
            [
                InlineKeyboardButton(text="➕ Ichki test", callback_data="adm:add_test_int"),
                InlineKeyboardButton(text="🔗 Tashqi test", callback_data="adm:add_test_ext"),
            ],
            [
                InlineKeyboardButton(
                    text=f"🔄 Haftalik avto-tozalash: {auto_state}",
                    callback_data="adm:toggle_auto",
                )
            ],
        ]
    )


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    user = message.from_user
    if not user:
        return
    upsert_user(user.id, user.username, user.full_name)
    admin = is_admin(user.id)
    await message.answer(
        "MC Club Nazoratchi v2 ga xush kelibsiz!\n\n"
        "Bo'limlar:\n"
        "• 📝 Vazifalar — amaliy topshiriqlar (`#vazifa`)\n"
        "• ✅ Testlar — ichki va tashqi testlar\n"
        "• 📅 Reja — rejadagi ishlar va eslatmalar\n"
        "• 🏆 Reyting — haftalik darajalar",
        reply_markup=main_menu_kb(admin=admin),
    )


@router.message(Command("set_group"))
async def cmd_set_group(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    if message.chat.type not in ("group", "supergroup"):
        await message.answer("Bu buyruqni guruh ichida yuboring.")
        return
    conn = get_conn()
    conn.execute("UPDATE settings SET group_id = ? WHERE id = 1", (message.chat.id,))
    conn.commit()
    conn.close()
    await message.answer(f"Guruh ulandi: `{message.chat.id}`", parse_mode="Markdown")


@router.message(F.text == "🛠 Admin panel")
@router.message(Command("panel"))
async def cmd_panel(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    s = get_settings()
    await message.answer("🛠 Admin boshqaruv paneli:", reply_markup=admin_panel_kb(s))


@router.message(F.text == "📌 Mening holatim")
async def cmd_status(message: Message) -> None:
    if not message.from_user:
        return
    s = get_settings()
    conn = get_conn()
    u = conn.execute(
        "SELECT strikes, is_banned FROM users WHERE user_id = ?",
        (message.from_user.id,),
    ).fetchone()
    conn.close()
    strikes = u["strikes"] if u else 0
    banned = u["is_banned"] if u else 0
    await message.answer(
        f"📌 Sizning holatingiz:\n"
        f"• Haftalik strike: {strikes} / {s['weekly_strike_limit']}\n"
        f"• Guruh holati: {'Chetlatilgan (admin orqali qaytish)' if banned else 'Faol'}"
    )


@router.message(F.text == "📅 Reja")
async def cmd_plans(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, title, kind, deadline_at, external_url FROM plans WHERE status = 'active' ORDER BY deadline_at ASC LIMIT 10"
    ).fetchall()
    conn.close()
    if not rows:
        await message.answer("📅 Hozircha faol reja yo'q.")
        return
    lines = ["📅 Faol reja:"]
    for r in rows:
        url_part = f" — {r['external_url']}" if r["external_url"] else ""
        lines.append(f"• [{r['kind'].upper()}] {r['title']} (dedlayn: {r['deadline_at']}){url_part}")
    await message.answer("\n".join(lines))


@router.message(F.text == "📝 Vazifalar")
async def cmd_tasks(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, title, deadline_at FROM plans WHERE status = 'active' AND kind = 'task' ORDER BY deadline_at ASC"
    ).fetchall()
    conn.close()
    if not rows:
        await message.answer("📝 Hozircha faol vazifa yo'q. Topshiriqni `#vazifa` bilan yuboring.")
        return
    text = "📝 Faol vazifalar:\n" + "\n".join(
        f"• {r['title']} (dedlayn: {r['deadline_at']})" for r in rows
    )
    text += "\n\nTopshirish: matn, havola yoki faylga `#vazifa` qo'shib yuboring."
    await message.answer(text)


@router.message(F.text == "✅ Testlar")
async def cmd_tests(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, title, mode, external_url FROM tests WHERE is_active = 1 ORDER BY id DESC LIMIT 10"
    ).fetchall()
    conn.close()
    if not rows:
        await message.answer("✅ Hozircha faol testlar yo'q.")
        return
    buttons = []
    for r in rows:
        if r["mode"] == "external" and r["external_url"]:
            buttons.append([InlineKeyboardButton(text=f"🔗 {r['title']}", url=r["external_url"])])
        else:
            buttons.append([InlineKeyboardButton(text=f"▶️ {r['title']}", callback_data=f"test:start:{r['id']}")])
    await message.answer("✅ Testlar:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.message(F.text == "🏆 Reyting")
async def cmd_leaderboard(message: Message) -> None:
    wk = current_week_key()
    rows = get_weekly_leaderboard(wk, limit=10)
    if not rows:
        await message.answer(f"🏆 {wk} reytingida hali natija yo'q.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 Haftalik reyting ({wk}):"]
    for idx, r in enumerate(rows):
        prefix = medals[idx] if idx < 3 else f"{idx + 1}."
        grade_txt = GRADE_LABELS.get(r["top_grade"] or "", "")
        lines.append(f"{prefix} {r['full_name']} — {r['total_score']} ball ({grade_txt})")
    await message.answer("\n".join(lines))


# #vazifa qabul qilish va mentor baholashi
@router.message(F.text.contains("#vazifa") | F.caption.contains("#vazifa"))
async def handle_task_submission(message: Message) -> None:
    if not message.from_user:
        return
    user = message.from_user
    upsert_user(user.id, user.username, user.full_name)
    content = message.text or message.caption or "[media]"

    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO task_submissions (plan_id, user_id, content, status, submitted_at)
        VALUES (NULL, ?, ?, 'pending', ?)
        """,
        (user.id, content, now_tz().isoformat()),
    )
    sub_id = cur.lastrowid
    conn.commit()
    admins = [r["user_id"] for r in cur.execute("SELECT user_id FROM admins").fetchall()]
    conn.close()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="A'lo", callback_data=f"rev:{sub_id}:alo"),
                InlineKeyboardButton(text="Yaxshi", callback_data=f"rev:{sub_id}:yaxshi"),
            ],
            [
                InlineKeyboardButton(text="Qoniqarli", callback_data=f"rev:{sub_id}:qoniqarli"),
                InlineKeyboardButton(text="Qaytarish", callback_data=f"rev:{sub_id}:talabga_javob_bermaydi"),
            ],
        ]
    )

    for adm_id in admins:
        try:
            await message.bot.send_message(
                adm_id,
                f"📥 Yangi vazifa #{sub_id}\nKimdan: {user.full_name} (`{user.id}`)\n\n{content[:600]}",
                parse_mode="Markdown",
                reply_markup=kb,
            )
        except Exception:
            pass

    await message.reply("✅ Vazifangiz tekshiruvga yuborildi.")


@router.callback_query(F.data.startswith("rev:"))
async def cb_review_task(call: CallbackQuery) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return
    _, sub_id_s, grade = call.data.split(":")
    sub_id = int(sub_id_s)
    points = GRADE_POINTS.get(grade, 0)

    conn = get_conn()
    row = conn.execute("SELECT user_id, status FROM task_submissions WHERE id = ?", (sub_id,)).fetchone()
    if not row:
        conn.close()
        await call.answer("Topilmadi", show_alert=True)
        return

    status = "rejected" if grade == "talabga_javob_bermaydi" else "approved"
    conn.execute(
        "UPDATE task_submissions SET status = ?, grade = ?, reviewed_by = ? WHERE id = ?",
        (status, grade, call.from_user.id, sub_id),
    )
    conn.commit()
    conn.close()

    record_weekly_result(row["user_id"], "task", grade, points)

    try:
        await call.bot.send_message(
            row["user_id"],
            f"📝 Vazifangiz baholandi: *{GRADE_LABELS[grade]}* ({points} ball).",
            parse_mode="Markdown",
        )
    except Exception:
        pass

    await call.message.edit_text(f"{call.message.text}\n\n✅ Baholandi: {GRADE_LABELS[grade]}")
    await call.answer("Saqlandi")


# Ichki test yechish
@router.callback_query(F.data.startswith("test:start:"))
async def cb_start_test(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user:
        return
    test_id = int(call.data.split(":")[2])
    conn = get_conn()
    test = conn.execute("SELECT * FROM tests WHERE id = ? AND is_active = 1", (test_id,)).fetchone()
    conn.close()
    if not test:
        await call.answer("Test topilmadi", show_alert=True)
        return
    questions = json.loads(test["questions_json"] or "[]")
    if not questions:
        await call.answer("Savollar yo'q", show_alert=True)
        return

    await state.set_state(TestStates.taking_test)
    await state.update_data(test_id=test_id, q_idx=0, correct=0, questions=questions)

    q = questions[0]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=opt, callback_data=f"ans:{i}")]
            for i, opt in enumerate(q["options"])
        ]
    )
    await call.message.answer(f"❓ Savol 1/{len(questions)}: {q['q']}", reply_markup=kb)
    await call.answer()


@router.callback_query(TestStates.taking_test, F.data.startswith("ans:"))
async def cb_answer_test(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user:
        return
    choice = int(call.data.split(":")[1])
    data = await state.get_data()
    questions = data["questions"]
    q_idx = data["q_idx"]
    correct = data["correct"]

    if choice == questions[q_idx]["answer"]:
        correct += 1

    q_idx += 1
    if q_idx < len(questions):
        await state.update_data(q_idx=q_idx, correct=correct)
        q = questions[q_idx]
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=opt, callback_data=f"ans:{i}")]
                for i, opt in enumerate(q["options"])
            ]
        )
        await call.message.edit_text(f"❓ Savol {q_idx + 1}/{len(questions)}: {q['q']}", reply_markup=kb)
    else:
        total = len(questions)
        percent = (correct / total) * 100
        grade = score_to_grade(percent)
        points = GRADE_POINTS[grade]

        conn = get_conn()
        conn.execute(
            """
            INSERT INTO test_results (test_id, user_id, score, total, grade, submitted_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(test_id, user_id) DO UPDATE SET
                score = excluded.score,
                total = excluded.total,
                grade = excluded.grade,
                submitted_at = excluded.submitted_at
            """,
            (data["test_id"], call.from_user.id, correct, total, grade, now_tz().isoformat()),
        )
        conn.commit()
        conn.close()

        record_weekly_result(call.from_user.id, "test", grade, points)
        await state.clear()
        await call.message.edit_text(
            f"✅ Test yakunlandi!\nNatija: {correct}/{total} ({percent:.0f}%)\nDaraja: {GRADE_LABELS[grade]} ({points} ball)"
        )
    await call.answer()


# Admin callbacklar
@router.callback_query(F.data == "adm:limit")
async def cb_adm_limit(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.waiting_strike_limit)
    await call.message.answer("Haftalik strike limitini kiriting (masalan: 3):")
    await call.answer()


@router.message(AdminStates.waiting_strike_limit)
async def msg_set_limit(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("Faqat musbat son kiriting.")
        return
    val = max(1, int(message.text))
    conn = get_conn()
    conn.execute("UPDATE settings SET weekly_strike_limit = ? WHERE id = 1", (val,))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer(f"✅ Haftalik strike limiti {val} ga o'zgartirildi.")


@router.callback_query(F.data == "adm:clear_all")
async def cb_clear_all(call: CallbackQuery) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    n = archive_and_reset_strikes("manual_all", reset_by=call.from_user.id)
    await call.message.answer(f"🧹 Barcha foydalanuvchilarning jarimasi arxivlandi va tozalandi ({n} ta yozuv).")
    await call.answer()


@router.callback_query(F.data == "adm:clear_user")
async def cb_clear_user(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.waiting_clear_user_id)
    await call.message.answer("Jarimasini tozalamoqchi bo'lgan foydalanuvchi Telegram ID sini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_clear_user_id)
async def msg_clear_user(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("To'g'ri raqamli ID kiriting.")
        return
    uid = int(message.text)
    archive_and_reset_strikes("manual_user", reset_by=message.from_user.id, target_user_id=uid)
    await state.clear()
    await message.answer(f"🧹 `{uid}` jarimasi arxivlandi va tozalandi.", parse_mode="Markdown")


@router.callback_query(F.data == "adm:unban")
async def cb_unban_prompt(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.waiting_unban_user_id)
    await call.message.answer("Guruhga qaytarmoqchi bo'lgan foydalanuvchi Telegram ID sini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_unban_user_id)
async def msg_unban_user(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("To'g'ri raqamli ID kiriting.")
        return
    uid = int(message.text)
    s = get_settings()
    group_id = s["group_id"]
    if not group_id:
        await message.answer("Avval guruhni /set_group bilan ulang.")
        await state.clear()
        return
    try:
        await message.bot.unban_chat_member(chat_id=group_id, user_id=uid, only_if_banned=True)
    except Exception as e:
        logger.warning("Unban xato: %s", e)

    conn = get_conn()
    conn.execute("UPDATE users SET is_banned = 0, strikes = 0 WHERE user_id = ?", (uid,))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer(f"♻️ `{uid}` guruhga qaytarildi (unban + strike 0).", parse_mode="Markdown")


@router.callback_query(F.data == "adm:toggle_auto")
async def cb_toggle_auto(call: CallbackQuery) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    s = get_settings()
    new_val = 0 if s["auto_weekly_reset"] else 1
    conn = get_conn()
    conn.execute("UPDATE settings SET auto_weekly_reset = ? WHERE id = 1", (new_val,))
    conn.commit()
    conn.close()
    await call.message.edit_reply_markup(reply_markup=admin_panel_kb(get_settings()))
    await call.answer("Yangilandi")


@router.callback_query(F.data == "adm:add_plan")
async def cb_add_plan(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.waiting_plan_title)
    await call.message.answer("Reja nomini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_plan_title)
async def msg_plan_title(message: Message, state: FSMContext) -> None:
    await state.update_data(title=message.text.strip())
    await state.set_state(AdminStates.waiting_plan_kind)
    await message.answer("Turi: `task`, `test` yoki `event` deb yozing:", parse_mode="Markdown")


@router.message(AdminStates.waiting_plan_kind)
async def msg_plan_kind(message: Message, state: FSMContext) -> None:
    kind = (message.text or "").strip().lower()
    if kind not in ("task", "test", "event"):
        await message.answer("Faqat `task`, `test` yoki `event`.", parse_mode="Markdown")
        return
    await state.update_data(kind=kind)
    await state.set_state(AdminStates.waiting_plan_deadline)
    await message.answer("Dedlaynni `YYYY-MM-DD HH:MM` formatida kiriting (Asia/Tashkent):", parse_mode="Markdown")


@router.message(AdminStates.waiting_plan_deadline)
async def msg_plan_deadline(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").strip()
    try:
        datetime.strptime(txt, "%Y-%m-%d %H:%M")
    except ValueError:
        await message.answer("Format noto'g'ri. Masalan: `2026-12-25 20:00`", parse_mode="Markdown")
        return
    await state.update_data(deadline=txt)
    await state.set_state(AdminStates.waiting_plan_url)
    await message.answer("Havola kiriting yoki `-` deb yozing:")


@router.message(AdminStates.waiting_plan_url)
async def msg_plan_url(message: Message, state: FSMContext) -> None:
    url = "" if (message.text or "").strip() == "-" else (message.text or "").strip()
    data = await state.get_data()
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO plans (title, kind, external_url, deadline_at, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (data["title"], data["kind"], url, data["deadline"], now_tz().isoformat()),
    )
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Reja qo'shildi.")


@router.callback_query(F.data.in_(("adm:add_test_int", "adm:add_test_ext")))
async def cb_add_test(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        return
    mode = "external" if call.data.endswith("ext") else "internal"
    await state.update_data(test_mode=mode)
    await state.set_state(AdminStates.waiting_test_title)
    await call.message.answer("Test nomini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_test_title)
async def msg_test_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.update_data(test_title=(message.text or "").strip())
    if data.get("test_mode") == "external":
        await state.set_state(AdminStates.waiting_test_url)
        await message.answer("Tashqi test havolasini yuboring:")
    else:
        await state.set_state(AdminStates.waiting_test_questions)
        await message.answer(
            'Savollarni JSON ro\'yxat ko\'rinishida yuboring:\n'
            '[{"q":"2+2?","options":["3","4"],"answer":1}]'
        )


@router.message(AdminStates.waiting_test_url)
async def msg_test_url(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    conn = get_conn()
    conn.execute(
        "INSERT INTO tests (title, mode, external_url, questions_json, created_at) VALUES (?, 'external', ?, '[]', ?)",
        (data["test_title"], (message.text or "").strip(), now_tz().isoformat()),
    )
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Tashqi test qo'shildi.")


@router.message(AdminStates.waiting_test_questions)
async def msg_test_questions(message: Message, state: FSMContext) -> None:
    try:
        questions = json.loads(message.text or "[]")
        assert isinstance(questions, list) and len(questions) > 0
    except Exception:
        await message.answer("JSON format xato. Qayta urinib ko'ring.")
        return
    data = await state.get_data()
    conn = get_conn()
    conn.execute(
        "INSERT INTO tests (title, mode, external_url, questions_json, created_at) VALUES (?, 'internal', '', ?, ?)",
        (data["test_title"], json.dumps(questions, ensure_ascii=False), now_tz().isoformat()),
    )
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Ichki test qo'shildi.")


# Avtomatik vazifalar (APScheduler)
async def job_plan_reminders(bot: Bot) -> None:
    s = get_settings()
    group_id = s["group_id"]
    if not group_id:
        return
    now = now_tz().replace(tzinfo=None)
    conn = get_conn()
    rows = conn.execute("SELECT * FROM plans WHERE status = 'active'").fetchall()

    for r in rows:
        try:
            dl = datetime.strptime(r["deadline_at"], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        diff = dl - now
        if timedelta(hours=23, minutes=30) <= diff <= timedelta(hours=24, minutes=30) and not r["notified_24h"]:
            await bot.send_message(group_id, f"⏰ Eslatma (24s): {r['title']} [{r['kind']}] — {r['deadline_at']}")
            conn.execute("UPDATE plans SET notified_24h = 1 WHERE id = ?", (r["id"],))
        elif timedelta(hours=1, minutes=30) <= diff <= timedelta(hours=2, minutes=30) and not r["notified_2h"]:
            await bot.send_message(group_id, f"🚨 Eslatma (2s): {r['title']} [{r['kind']}] — {r['deadline_at']}")
            conn.execute("UPDATE plans SET notified_2h = 1 WHERE id = ?", (r["id"],))

    conn.commit()
    conn.close()


async def job_weekly_leaderboard(bot: Bot) -> None:
    s = get_settings()
    group_id = s["group_id"]
    if not group_id:
        return
    wk = current_week_key()
    rows = get_weekly_leaderboard(wk, limit=5)
    if not rows:
        return
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    lines = [f"🏁 Haftalik yakuniy reyting ({wk}):"]
    for i, r in enumerate(rows):
        lines.append(f"{medals[i]} {r['full_name']} — {r['total_score']} ball")
    await bot.send_message(group_id, "\n".join(lines))


async def job_weekly_strike_reset(bot: Bot) -> None:
    s = get_settings()
    if not s["auto_weekly_reset"]:
        return
    n = archive_and_reset_strikes("auto", reset_by=None)
    if s["group_id"]:
        await bot.send_message(
            s["group_id"],
            f"🔄 Haftalik strike hisoblagichi tozalandi ({n} ta yozuv arxivlandi). Yangi hafta boshlandi!",
        )


async def start_health_server() -> web.AppRunner:
    async def health(_request: web.Request) -> web.Response:
        return web.Response(text="OK")

    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    return runner


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN .env da ko'rsatilmagan")
    init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    scheduler = AsyncIOScheduler(timezone=TZ)
    scheduler.add_job(job_plan_reminders, "interval", minutes=15, args=[bot])
    scheduler.add_job(job_weekly_leaderboard, "cron", day_of_week="sun", hour=23, minute=50, args=[bot])
    scheduler.add_job(job_weekly_strike_reset, "cron", day_of_week="sun", hour=23, minute=59, args=[bot])
    scheduler.start()

    runner = await start_health_server()
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
