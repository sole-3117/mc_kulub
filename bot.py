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
logger = logging.getLogger("mc_club_v2_full")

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
            rules_accepted INTEGER NOT NULL DEFAULT 0,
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
            rules_text TEXT DEFAULT 'Guruh qoidalariga amal qiling. Vazifalarni o''z vaqtida topshiring.',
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
            kind TEXT NOT NULL, -- task | test | event
            external_url TEXT DEFAULT '',
            deadline_at TEXT NOT NULL,
            notified_24h INTEGER NOT NULL DEFAULT 0,
            notified_2h INTEGER NOT NULL DEFAULT 0,
            deadline_processed INTEGER NOT NULL DEFAULT 0,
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
            status TEXT NOT NULL DEFAULT 'pending',
            grade TEXT,
            reviewed_by INTEGER,
            submitted_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS excuse_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER,
            user_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'internal',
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
            source_kind TEXT NOT NULL,
            grade TEXT NOT NULL,
            score INTEGER NOT NULL,
            submitted_at TEXT NOT NULL,
            PRIMARY KEY (week_key, user_id, source_kind)
        )
        """
    )

    # Eski v1 users jadvali bilan moslik
    cols = {r[1] for r in cur.execute("PRAGMA table_info(users)").fetchall()}
    if "rules_accepted" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN rules_accepted INTEGER NOT NULL DEFAULT 0")
    if "strikes" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN strikes INTEGER NOT NULL DEFAULT 0")
    if "is_banned" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0")

    pcols = {r[1] for r in cur.execute("PRAGMA table_info(plans)").fetchall()}
    if "deadline_processed" not in pcols:
        cur.execute("ALTER TABLE plans ADD COLUMN deadline_processed INTEGER NOT NULL DEFAULT 0")

    conn.commit()
    conn.close()


def is_owner(user_id: int) -> bool:
    return user_id == OWNER_ID


def is_admin(user_id: int) -> bool:
    if is_owner(user_id):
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
        INSERT INTO users (user_id, username, full_name, rules_accepted, strikes, is_banned, joined_at)
        VALUES (?, ?, ?, 0, 0, 0, ?)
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
        rows = cur.execute("SELECT user_id, strikes FROM users WHERE user_id = ?", (target_user_id,)).fetchall()
    else:
        rows = cur.execute("SELECT user_id, strikes FROM users WHERE strikes > 0").fetchall()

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


class AdminStates(StatesGroup):
    waiting_strike_limit = State()
    waiting_clear_user_id = State()
    waiting_unban_user_id = State()
    waiting_add_admin = State()
    waiting_remove_admin = State()
    waiting_guide_url = State()
    waiting_channel_id = State()
    waiting_rules_text = State()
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
        [KeyboardButton(text="📌 Mening holatim"), KeyboardButton(text="📖 Qoidalar")],
    ]
    if admin:
        rows.append([KeyboardButton(text="🛠 Admin panel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_panel_kb(settings: sqlite3.Row, owner: bool) -> InlineKeyboardMarkup:
    limit = settings["weekly_strike_limit"]
    auto_state = "ON" if settings["auto_weekly_reset"] else "OFF"
    rows = [
        [InlineKeyboardButton(text=f"⚙️ Strike limiti: {limit}/hafta", callback_data="adm:limit")],
        [
            InlineKeyboardButton(text="🧹 Barcha jarimani tozalash", callback_data="adm:clear_all"),
            InlineKeyboardButton(text="🎯 1 user jarimasi", callback_data="adm:clear_user"),
        ],
        [InlineKeyboardButton(text="♻️ Guruhga qaytarish (Unban)", callback_data="adm:unban")],
        [
            InlineKeyboardButton(text="➕ Reja qo'shish", callback_data="adm:add_plan"),
            InlineKeyboardButton(text="📋 Rejalar ro'yxati", callback_data="adm:list_plans"),
        ],
        [
            InlineKeyboardButton(text="➕ Ichki test", callback_data="adm:add_test_int"),
            InlineKeyboardButton(text="🔗 Tashqi test", callback_data="adm:add_test_ext"),
        ],
        [
            InlineKeyboardButton(text="🔗 Qo'llanma URL", callback_data="adm:guide"),
            InlineKeyboardButton(text="📜 Qoidalar", callback_data="adm:rules"),
        ],
        [InlineKeyboardButton(text="📢 Kanal ID", callback_data="adm:channel")],
        [InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats")],
        [
            InlineKeyboardButton(
                text=f"🔄 Haftalik avto-tozalash: {auto_state}",
                callback_data="adm:toggle_auto",
            )
        ],
    ]
    if owner:
        rows.append(
            [
                InlineKeyboardButton(text="➕ Admin", callback_data="adm:add_admin"),
                InlineKeyboardButton(text="➖ Admin", callback_data="adm:del_admin"),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    user = message.from_user
    if not user:
        return
    upsert_user(user.id, user.username, user.full_name)
    admin = is_admin(user.id)
    await message.answer(
        "MC Club Nazoratchi v2 ga xush kelibsiz!\n\n"
        "• 📝 Vazifalar (`#vazifa`)\n"
        "• ✅ Testlar (ichki va tashqi)\n"
        "• 📅 Reja va eslatmalar\n"
        "• 🏆 Reyting (darajalar)\n"
        "• `/reg`, `/qoidalar`, `/uzr sabab`",
        reply_markup=main_menu_kb(admin=admin),
    )


@router.message(Command("reg"))
async def cmd_reg(message: Message) -> None:
    if not message.from_user:
        return
    u = message.from_user
    upsert_user(u.id, u.username, u.full_name)
    await message.answer("✅ Ro'yxatdan o'tdingiz.")


@router.message(Command("qoidalar"))
@router.message(Command("shartlar"))
@router.message(Command("help"))
@router.message(F.text == "📖 Qoidalar")
async def cmd_rules(message: Message) -> None:
    s = get_settings()
    conn = get_conn()
    task = conn.execute(
        "SELECT title, deadline_at FROM plans WHERE status = 'active' AND kind = 'task' ORDER BY deadline_at ASC LIMIT 1"
    ).fetchone()
    conn.close()
    task_txt = f"\nFaol vazifa: {task['title']} ({task['deadline_at']})" if task else ""
    guide_txt = f"\nQo'llanma: {s['guide_url']}" if s["guide_url"] else ""
    await message.answer(f"📖 Qoidalar:\n{s['rules_text']}{guide_txt}{task_txt}")


@router.message(Command("read"))
@router.message(Command("doc"))
async def cmd_doc(message: Message) -> None:
    s = get_settings()
    if not s["guide_url"]:
        await message.answer("Qo'llanma havolasi hali kiritilmagan.")
        return
    if message.reply_to_message:
        await message.reply_to_message.reply(f"📚 Qo'llanma: {s['guide_url']}")
    else:
        await message.answer(f"📚 Qo'llanma: {s['guide_url']}")


@router.message(Command("uzr"))
async def cmd_excuse(message: Message) -> None:
    if not message.from_user or not message.text:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Foydalanish: `/uzr sabab`", parse_mode="Markdown")
        return
    reason = parts[1].strip()

    conn = get_conn()
    task = conn.execute(
        "SELECT id, title, deadline_at FROM plans WHERE status = 'active' AND kind = 'task' ORDER BY deadline_at ASC LIMIT 1"
    ).fetchone()
    if task:
        try:
            dl = datetime.strptime(task["deadline_at"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
            if dl - now_tz() < timedelta(hours=12):
                conn.close()
                await message.answer("Uzr so'rovi dedlayndan kamida 12 soat oldin yuborilishi kerak.")
                return
        except ValueError:
            pass

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO excuse_requests (plan_id, user_id, reason, created_at) VALUES (?, ?, ?, ?)",
        (task["id"] if task else None, message.from_user.id, reason, now_tz().isoformat()),
    )
    req_id = cur.lastrowid
    conn.commit()
    admins = [r["user_id"] for r in cur.execute("SELECT user_id FROM admins").fetchall()]
    conn.close()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"exc:{req_id}:ok"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"exc:{req_id}:no"),
            ]
        ]
    )
    for aid in admins:
        try:
            await message.bot.send_message(
                aid,
                f"🙏 Uzr so'rovi #{req_id}\nKimdan: {message.from_user.full_name} (`{message.from_user.id}`)\nSabab: {reason}",
                parse_mode="Markdown",
                reply_markup=kb,
            )
        except Exception:
            pass
    await message.answer("✅ Uzr so'rovingiz adminlarga yuborildi.")


@router.callback_query(F.data.startswith("exc:"))
async def cb_excuse(call: CallbackQuery) -> None:
    if not call.from_user or not is_admin(call.from_user.id):
        await call.answer("Ruxsat yo'q", show_alert=True)
        return
    _, req_id_s, decision = call.data.split(":")
    req_id = int(req_id_s)
    status = "approved" if decision == "ok" else "rejected"
    conn = get_conn()
    row = conn.execute("SELECT user_id FROM excuse_requests WHERE id = ?", (req_id,)).fetchone()
    conn.execute("UPDATE excuse_requests SET status = ? WHERE id = ?", (status, req_id))
    conn.commit()
    conn.close()
    if row:
        try:
            await call.bot.send_message(
                row["user_id"],
                f"Uzr so'rovingiz: {'tasdiqlandi ✅' if decision == 'ok' else 'rad etildi ❌'}",
            )
        except Exception:
            pass
    await call.message.edit_text(f"{call.message.text}\n\nHolat: {status}")
    await call.answer("Saqlandi")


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


@router.message(Command("new_task"))
async def cmd_new_task(message: Message, state: FSMContext) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    await state.update_data(kind="task")
    await state.set_state(AdminStates.waiting_plan_title)
    await message.answer("Yangi vazifa nomini kiriting:")


@router.message(F.text == "🛠 Admin panel")
@router.message(Command("panel"))
async def cmd_panel(message: Message) -> None:
    if not message.from_user or not is_admin(message.from_user.id):
        return
    s = get_settings()
    await message.answer("🛠 Admin boshqaruv paneli:", reply_markup=admin_panel_kb(s, is_owner(message.from_user.id)))


@router.message(F.text == "📌 Mening holatim")
async def cmd_status(message: Message) -> None:
    if not message.from_user:
        return
    s = get_settings()
    conn = get_conn()
    u = conn.execute("SELECT strikes, is_banned FROM users WHERE user_id = ?", (message.from_user.id,)).fetchone()
    conn.close()
    strikes = u["strikes"] if u else 0
    banned = u["is_banned"] if u else 0
    await message.answer(
        f"📌 Holatingiz:\n• Haftalik strike: {strikes} / {s['weekly_strike_limit']}\n"
        f"• Guruh: {'Chetlatilgan (admin orqali qaytish)' if banned else 'Faol'}"
    )


@router.message(F.text == "📅 Reja")
async def cmd_plans(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute(
        "SELECT title, kind, deadline_at, external_url FROM plans WHERE status = 'active' ORDER BY deadline_at ASC LIMIT 10"
    ).fetchall()
    conn.close()
    if not rows:
        await message.answer("📅 Faol reja yo'q.")
        return
    lines = ["📅 Faol reja:"]
    for r in rows:
        url = f" — {r['external_url']}" if r["external_url"] else ""
        lines.append(f"• [{r['kind'].upper()}] {r['title']} ({r['deadline_at']}){url}")
    await message.answer("\n".join(lines))


@router.message(F.text == "📝 Vazifalar")
async def cmd_tasks(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute(
        "SELECT title, deadline_at FROM plans WHERE status = 'active' AND kind = 'task' ORDER BY deadline_at ASC"
    ).fetchall()
    conn.close()
    if not rows:
        await message.answer("📝 Faol vazifa yo'q. `#vazifa` bilan yuborish mumkin.")
        return
    await message.answer(
        "📝 Faol vazifalar:\n"
        + "\n".join(f"• {r['title']} ({r['deadline_at']})" for r in rows)
        + "\n\nTopshirish: matn, havola yoki faylga `#vazifa` qo'shing."
    )


@router.message(F.text == "✅ Testlar")
async def cmd_tests(message: Message) -> None:
    conn = get_conn()
    rows = conn.execute("SELECT id, title, mode, external_url FROM tests WHERE is_active = 1 ORDER BY id DESC LIMIT 10").fetchall()
    conn.close()
    if not rows:
        await message.answer("✅ Faol testlar yo'q.")
        return
    kb = [
        [InlineKeyboardButton(text=f"🔗 {r['title']}", url=r["external_url"])]
        if (r["mode"] == "external" and r["external_url"])
        else [InlineKeyboardButton(text=f"▶️ {r['title']}", callback_data=f"test:start:{r['id']}")]
        for r in rows
    ]
    await message.answer("✅ Testlar:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


@router.message(F.text == "🏆 Reyting")
async def cmd_leaderboard(message: Message) -> None:
    wk = current_week_key()
    rows = get_weekly_leaderboard(wk, limit=10)
    if not rows:
        await message.answer(f"🏆 {wk} reytingida hali natija yo'q.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 Haftalik reyting ({wk}):"]
    for i, r in enumerate(rows):
        p = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{p} {r['full_name']} — {r['total_score']} ball ({GRADE_LABELS.get(r['top_grade'] or '', '')})")
    await message.answer("\n".join(lines))


# Yangi a'zo kirganda qoidalar tasdiqlanmaguncha yozishni cheklash
@router.message(F.chat.type.in_(("group", "supergroup")), F.new_chat_members)
async def on_new_member(message: Message) -> None:
    s = get_settings()
    for m in message.new_chat_members:
        if m.is_bot:
            continue
        upsert_user(m.id, m.username, m.full_name)
        try:
            await message.chat.restrict(
                user_id=m.id,
                permissions={"can_send_messages": False},
            )
        except Exception:
            pass
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✅ Qoidalarni qabul qilaman", callback_data="rules:accept")]]
    )
    await message.answer(f"Xush kelibsiz!\n\n{s['rules_text']}", reply_markup=kb)


@router.callback_query(F.data == "rules:accept")
async def cb_accept_rules(call: CallbackQuery) -> None:
    if not call.from_user:
        return
    conn = get_conn()
    conn.execute("UPDATE users SET rules_accepted = 1 WHERE user_id = ?", (call.from_user.id,))
    conn.commit()
    conn.close()
    if call.message and call.message.chat.type in ("group", "supergroup"):
        try:
            await call.message.chat.restrict(
                user_id=call.from_user.id,
                permissions={
                    "can_send_messages": True,
                    "can_send_media_messages": True,
                    "can_send_other_messages": True,
                },
            )
        except Exception:
            pass
    await call.answer("Qoidalar qabul qilindi ✅", show_alert=True)


@router.message(F.text.contains("#vazifa") | F.caption.contains("#vazifa"))
async def handle_task_submission(message: Message) -> None:
    if not message.from_user:
        return
    u = message.from_user
    upsert_user(u.id, u.username, u.full_name)
    content = message.text or message.caption or "[media]"

    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO task_submissions (user_id, content, status, submitted_at) VALUES (?, ?, 'pending', ?)",
        (u.id, content, now_tz().isoformat()),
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
    for aid in admins:
        try:
            await message.bot.send_message(aid, f"📥 Vazifa #{sub_id} — {u.full_name} (`{u.id}`)\n\n{content[:600]}", parse_mode="Markdown", reply_markup=kb)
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
    row = conn.execute("SELECT user_id FROM task_submissions WHERE id = ?", (sub_id,)).fetchone()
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
        await call.bot.send_message(row["user_id"], f"📝 Vazifa baholandi: *{GRADE_LABELS[grade]}* ({points} ball).", parse_mode="Markdown")
    except Exception:
        pass
    await call.message.edit_text(f"{call.message.text}\n\n✅ Baholandi: {GRADE_LABELS[grade]}")
    await call.answer("Saqlandi")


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
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=o, callback_data=f"ans:{i}")] for i, o in enumerate(q["options"])])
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
    correct = data["correct"] + (1 if choice == questions[data["q_idx"]]["answer"] else 0)
    q_idx += 1

    if q_idx < len(questions):
        await state.update_data(q_idx=q_idx, correct=correct)
        q = questions[q_idx]
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=o, callback_data=f"ans:{i}")] for i, o in enumerate(q["options"])])
        await call.message.edit_text(f"❓ Savol {q_idx + 1}/{len(questions)}: {q['q']}", reply_markup=kb)
    else:
        total = len(questions)
        pct = (correct / total) * 100
        grade = score_to_grade(pct)
        pts = GRADE_POINTS[grade]
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO test_results (test_id, user_id, score, total, grade, submitted_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(test_id, user_id) DO UPDATE SET
                score = excluded.score, total = excluded.total, grade = excluded.grade, submitted_at = excluded.submitted_at
            """,
            (data["test_id"], call.from_user.id, correct, total, grade, now_tz().isoformat()),
        )
        conn.commit()
        conn.close()
        record_weekly_result(call.from_user.id, "test", grade, pts)
        await state.clear()
        await call.message.edit_text(f"✅ Test yakunlandi!\n{correct}/{total} ({pct:.0f}%) — {GRADE_LABELS[grade]} ({pts} ball)")
    await call.answer()


# Admin callbacklar
@router.callback_query(F.data == "adm:limit")
async def cb_adm_limit(call: CallbackQuery, state: FSMContext) -> None:
    if call.from_user and is_admin(call.from_user.id):
        await state.set_state(AdminStates.waiting_strike_limit)
        await call.message.answer("Haftalik strike limitini kiriting (masalan: 3):")
    await call.answer()


@router.message(AdminStates.waiting_strike_limit)
async def msg_set_limit(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("Musbat son kiriting.")
        return
    val = max(1, int(message.text))
    conn = get_conn()
    conn.execute("UPDATE settings SET weekly_strike_limit = ? WHERE id = 1", (val,))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer(f"✅ Strike limiti: {val}/hafta")


@router.callback_query(F.data == "adm:clear_all")
async def cb_clear_all(call: CallbackQuery) -> None:
    if call.from_user and is_admin(call.from_user.id):
        n = archive_and_reset_strikes("manual_all", reset_by=call.from_user.id)
        await call.message.answer(f"🧹 Barcha jarimalar arxivlandi va tozalandi ({n} ta).")
    await call.answer()


@router.callback_query(F.data == "adm:clear_user")
async def cb_clear_user(call: CallbackQuery, state: FSMContext) -> None:
    if call.from_user and is_admin(call.from_user.id):
        await state.set_state(AdminStates.waiting_clear_user_id)
        await call.message.answer("User Telegram ID sini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_clear_user_id)
async def msg_clear_user(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("Raqamli ID kiriting.")
        return
    uid = int(message.text)
    archive_and_reset_strikes("manual_user", reset_by=message.from_user.id, target_user_id=uid)
    await state.clear()
    await message.answer(f"🧹 `{uid}` jarimasi tozalandi.", parse_mode="Markdown")


@router.callback_query(F.data == "adm:unban")
async def cb_unban(call: CallbackQuery, state: FSMContext) -> None:
    if call.from_user and is_admin(call.from_user.id):
        await state.set_state(AdminStates.waiting_unban_user_id)
        await call.message.answer("Guruhga qaytariladigan user ID sini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_unban_user_id)
async def msg_unban(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.isdigit():
        await message.answer("Raqamli ID kiriting.")
        return
    uid = int(message.text)
    s = get_settings()
    if s["group_id"]:
        try:
            await message.bot.unban_chat_member(chat_id=s["group_id"], user_id=uid, only_if_banned=True)
        except Exception as e:
            logger.warning("Unban xato: %s", e)
    conn = get_conn()
    conn.execute("UPDATE users SET is_banned = 0, strikes = 0 WHERE user_id = ?", (uid,))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer(f"♻️ `{uid}` guruhga qaytarildi.", parse_mode="Markdown")


@router.callback_query(F.data == "adm:list_plans")
async def cb_list_plans(call: CallbackQuery) -> None:
    conn = get_conn()
    rows = conn.execute("SELECT id, title, kind, deadline_at FROM plans WHERE status = 'active' ORDER BY id DESC LIMIT 10").fetchall()
    conn.close()
    if not rows:
        await call.message.answer("Faol rejalar yo'q.")
        await call.answer()
        return
    kb = [[InlineKeyboardButton(text=f"❌ #{r['id']} {r['title'][:25]}", callback_data=f"plan:close:{r['id']}")] for r in rows]
    await call.message.answer("Yopish uchun rejani tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await call.answer()


@router.callback_query(F.data.startswith("plan:close:"))
async def cb_close_plan(call: CallbackQuery) -> None:
    pid = int(call.data.split(":")[2])
    conn = get_conn()
    conn.execute("UPDATE plans SET status = 'closed' WHERE id = ?", (pid,))
    conn.commit()
    conn.close()
    await call.message.edit_text(f"Reja #{pid} yopildi.")
    await call.answer()


@router.callback_query(F.data == "adm:stats")
async def cb_stats(call: CallbackQuery) -> None:
    conn = get_conn()
    total_u = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    banned_u = conn.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1").fetchone()[0]
    active_p = conn.execute("SELECT COUNT(*) FROM plans WHERE status = 'active'").fetchone()[0]
    conn.close()
    await call.message.answer(f"📊 Statistika:\n• A'zolar: {total_u}\n• Chetlatilgan: {banned_u}\n• Faol rejalar: {active_p}")
    await call.answer()


@router.callback_query(F.data == "adm:toggle_auto")
async def cb_toggle_auto(call: CallbackQuery) -> None:
    s = get_settings()
    nv = 0 if s["auto_weekly_reset"] else 1
    conn = get_conn()
    conn.execute("UPDATE settings SET auto_weekly_reset = ? WHERE id = 1", (nv,))
    conn.commit()
    conn.close()
    await call.message.edit_reply_markup(reply_markup=admin_panel_kb(get_settings(), is_owner(call.from_user.id)))
    await call.answer("Yangilandi")


@router.callback_query(F.data == "adm:guide")
async def cb_guide(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_guide_url)
    await call.message.answer("Qo'llanma URL ni yuboring:")
    await call.answer()


@router.message(AdminStates.waiting_guide_url)
async def msg_guide(message: Message, state: FSMContext) -> None:
    conn = get_conn()
    conn.execute("UPDATE settings SET guide_url = ? WHERE id = 1", ((message.text or "").strip(),))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Saqlandi.")


@router.callback_query(F.data == "adm:rules")
async def cb_rules(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_rules_text)
    await call.message.answer("Yangi qoidalar matnini yuboring:")
    await call.answer()


@router.message(AdminStates.waiting_rules_text)
async def msg_rules(message: Message, state: FSMContext) -> None:
    conn = get_conn()
    conn.execute("UPDATE settings SET rules_text = ? WHERE id = 1", ((message.text or "").strip(),))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Qoidalar yangilandi.")


@router.callback_query(F.data == "adm:channel")
async def cb_channel(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_channel_id)
    await call.message.answer("Kanal ID ni kiriting (masalan: -1001234567890):")
    await call.answer()


@router.message(AdminStates.waiting_channel_id)
async def msg_channel(message: Message, state: FSMContext) -> None:
    try:
        cid = int((message.text or "").strip())
    except ValueError:
        await message.answer("Raqamli ID kiriting.")
        return
    conn = get_conn()
    conn.execute("UPDATE settings SET channel_id = ? WHERE id = 1", (cid,))
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Kanal ulandi.")


@router.callback_query(F.data.in_(("adm:add_admin", "adm:del_admin")))
async def cb_admin_mgmt(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not is_owner(call.from_user.id):
        await call.answer("Faqat bot egasi uchun", show_alert=True)
        return
    await state.set_state(AdminStates.waiting_add_admin if call.data.endswith("add") else AdminStates.waiting_remove_admin)
    await call.message.answer("Admin Telegram ID sini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_add_admin)
async def msg_add_admin(message: Message, state: FSMContext) -> None:
    if message.text and message.text.isdigit():
        conn = get_conn()
        conn.execute("INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (int(message.text),))
        conn.commit()
        conn.close()
        await state.clear()
        await message.answer("✅ Admin qo'shildi.")


@router.message(AdminStates.waiting_remove_admin)
async def msg_del_admin(message: Message, state: FSMContext) -> None:
    if message.text and message.text.isdigit():
        uid = int(message.text)
        if uid == OWNER_ID:
            await message.answer("Owner o'chirilmaydi.")
            return
        conn = get_conn()
        conn.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
        conn.commit()
        conn.close()
        await state.clear()
        await message.answer("✅ Admin o'chirildi.")


@router.callback_query(F.data == "adm:add_plan")
async def cb_add_plan(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.waiting_plan_title)
    await call.message.answer("Reja nomini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_plan_title)
async def msg_plan_title(message: Message, state: FSMContext) -> None:
    await state.update_data(title=(message.text or "").strip())
    data = await state.get_data()
    if data.get("kind") == "task":
        await state.set_state(AdminStates.waiting_plan_deadline)
        await message.answer("Dedlayn (`YYYY-MM-DD HH:MM`):")
    else:
        await state.set_state(AdminStates.waiting_plan_kind)
        await message.answer("Turi: `task`, `test` yoki `event`", parse_mode="Markdown")


@router.message(AdminStates.waiting_plan_kind)
async def msg_plan_kind(message: Message, state: FSMContext) -> None:
    k = (message.text or "").strip().lower()
    if k not in ("task", "test", "event"):
        await message.answer("Faqat `task`, `test` yoki `event`.", parse_mode="Markdown")
        return
    await state.update_data(kind=k)
    await state.set_state(AdminStates.waiting_plan_deadline)
    await message.answer("Dedlayn (`YYYY-MM-DD HH:MM`):")


@router.message(AdminStates.waiting_plan_deadline)
async def msg_plan_deadline(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").strip()
    try:
        datetime.strptime(txt, "%Y-%m-%d %H:%M")
    except ValueError:
        await message.answer("Format: `2026-12-25 20:00`", parse_mode="Markdown")
        return
    await state.update_data(deadline=txt)
    await state.set_state(AdminStates.waiting_plan_url)
    await message.answer("Havola yoki `-`:")


@router.message(AdminStates.waiting_plan_url)
async def msg_plan_url(message: Message, state: FSMContext) -> None:
    url = "" if (message.text or "").strip() == "-" else (message.text or "").strip()
    data = await state.get_data()
    conn = get_conn()
    conn.execute(
        "INSERT INTO plans (title, kind, external_url, deadline_at, created_at) VALUES (?, ?, ?, ?, ?)",
        (data["title"], data["kind"], url, data["deadline"], now_tz().isoformat()),
    )
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Reja saqlandi.")


@router.callback_query(F.data.in_(("adm:add_test_int", "adm:add_test_ext")))
async def cb_add_test(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(test_mode="external" if call.data.endswith("ext") else "internal")
    await state.set_state(AdminStates.waiting_test_title)
    await call.message.answer("Test nomini kiriting:")
    await call.answer()


@router.message(AdminStates.waiting_test_title)
async def msg_test_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.update_data(test_title=(message.text or "").strip())
    if data.get("test_mode") == "external":
        await state.set_state(AdminStates.waiting_test_url)
        await message.answer("Tashqi test havolasi:")
    else:
        await state.set_state(AdminStates.waiting_test_questions)
        await message.answer('JSON savollar: [{"q":"2+2?","options":["3","4"],"answer":1}]')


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
        qs = json.loads(message.text or "[]")
        assert isinstance(qs, list) and len(qs) > 0
    except Exception:
        await message.answer("JSON xato.")
        return
    data = await state.get_data()
    conn = get_conn()
    conn.execute(
        "INSERT INTO tests (title, mode, external_url, questions_json, created_at) VALUES (?, 'internal', '', ?, ?)",
        (data["test_title"], json.dumps(qs, ensure_ascii=False), now_tz().isoformat()),
    )
    conn.commit()
    conn.close()
    await state.clear()
    await message.answer("✅ Ichki test qo'shildi.")


# Dedlayn eslatmalari + faqat VAZIFALAR uchun strike va kick
async def job_plan_reminders_and_deadlines(bot: Bot) -> None:
    s = get_settings()
    group_id = s["group_id"]
    if not group_id:
        return
    now = now_tz().replace(tzinfo=None)
    conn = get_conn()
    plans = conn.execute("SELECT * FROM plans WHERE status = 'active'").fetchall()

    for p in plans:
        try:
            dl = datetime.strptime(p["deadline_at"], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        diff = dl - now

        if timedelta(hours=23, minutes=30) <= diff <= timedelta(hours=24, minutes=30) and not p["notified_24h"]:
            await bot.send_message(group_id, f"⏰ Eslatma (24s): {p['title']} [{p['kind']}] — {p['deadline_at']}")
            conn.execute("UPDATE plans SET notified_24h = 1 WHERE id = ?", (p["id"],))
        elif timedelta(hours=1, minutes=30) <= diff <= timedelta(hours=2, minutes=30) and not p["notified_2h"]:
            await bot.send_message(group_id, f"🚨 Eslatma (2s): {p['title']} [{p['kind']}] — {p['deadline_at']}")
            conn.execute("UPDATE plans SET notified_2h = 1 WHERE id = ?", (p["id"],))

        # Faqat vazifa dedlayni tugaganda topshirmaganlarga strike berish
        if p["kind"] == "task" and now >= dl and not p["deadline_processed"]:
            submitted_ids = {
                r["user_id"]
                for r in conn.execute(
                    "SELECT DISTINCT user_id FROM task_submissions WHERE submitted_at <= ?",
                    (dl.isoformat(),),
                ).fetchall()
            }
            approved_excuses = {
                r["user_id"]
                for r in conn.execute(
                    "SELECT DISTINCT user_id FROM excuse_requests WHERE status = 'approved' AND plan_id = ?",
                    (p["id"],),
                ).fetchall()
            }
            users = conn.execute("SELECT user_id, full_name, strikes, is_banned FROM users WHERE is_banned = 0").fetchall()
            limit = s["weekly_strike_limit"]

            for u in users:
                if u["user_id"] in submitted_ids or u["user_id"] in approved_excuses:
                    continue
                new_strikes = u["strikes"] + 1
                record_weekly_result(u["user_id"], "task", "talabga_javob_bermaydi", 0)
                if new_strikes >= limit:
                    conn.execute("UPDATE users SET strikes = ?, is_banned = 1 WHERE user_id = ?", (new_strikes, u["user_id"]))
                    try:
                        await bot.ban_chat_member(chat_id=group_id, user_id=u["user_id"])
                        await bot.send_message(group_id, f"🚫 {u['full_name']} haftalik strike limitiga ({limit}) yetdi va guruhdan chetlatildi.")
                    except Exception:
                        pass
                else:
                    conn.execute("UPDATE users SET strikes = ? WHERE user_id = ?", (new_strikes, u["user_id"]))
            conn.execute("UPDATE plans SET deadline_processed = 1, status = 'closed' WHERE id = ?", (p["id"],))

    conn.commit()
    conn.close()


async def job_weekly_leaderboard(bot: Bot) -> None:
    s = get_settings()
    if not s["group_id"]:
        return
    wk = current_week_key()
    rows = get_weekly_leaderboard(wk, limit=5)
    if not rows:
        return
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    lines = [f"🏁 Haftalik yakuniy reyting ({wk}):"] + [f"{medals[i]} {r['full_name']} — {r['total_score']} ball" for i, r in enumerate(rows)]
    await bot.send_message(s["group_id"], "\n".join(lines))


async def job_weekly_strike_reset(bot: Bot) -> None:
    s = get_settings()
    if not s["auto_weekly_reset"]:
        return
    n = archive_and_reset_strikes("auto", reset_by=None)
    if s["group_id"]:
        await bot.send_message(s["group_id"], f"🔄 Haftalik strike tozalandi ({n} ta arxivlandi). Yangi hafta boshlandi!")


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
    scheduler.add_job(job_plan_reminders_and_deadlines, "interval", minutes=15, args=[bot])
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
