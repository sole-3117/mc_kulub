"""Rejalashtirilgan ishlar: dedlayn tekshiruvi, reja eslatmalari, dushanba reseti.

Hosting (masalan, Render) botni qayta ishga tushirsa yoki uxlatib qo'ysa ham hech narsa yo'qolmaydi:
barcha holat bazada saqlanadi, `catch_up()` esa ishga tushganda o'tkazib yuborilgan ishlarni bajaradi.
Har bir ish bir marta bajariladi (bazadagi belgilar orqali).
"""
import logging
from datetime import date, datetime, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.jobstores.base import JobLookupError
from apscheduler.triggers.cron import CronTrigger

import config
import db
import rating
import rules
from loader import bot, scheduler
from utils import (
    announce, esc, fmt_dt, mention, monday_of, notify_admins, now_uz, safe_send,
)

logger = logging.getLogger(__name__)

PLAN_KINDS = {"vazifa": "📝 Vazifa", "test": "🧪 Test", "boshqa": "📌 Boshqa"}
UNKNOWN = "Noma'lum"


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=config.TZ)


def _remove_job(job_id: str) -> None:
    try:
        scheduler.remove_job(job_id)
    except JobLookupError:
        pass


# ==========================================================
# Vazifa dedlayni -> jarimalar
# ==========================================================
def schedule_task(task_id: int, deadline: datetime) -> None:
    scheduler.add_job(
        check_task_deadline, "date", run_date=_aware(deadline),
        args=[task_id], id=f"task_{task_id}", replace_existing=True,
    )


async def check_task_deadline(task_id: int) -> None:
    """Dedlayn tugaganda: topshirmaganlarga jarima, limitga yetganlarni chiqarish."""
    limit, _weeks = rules.strike_rule()

    async def body(con):
        task = await con.fetchrow(
            "UPDATE tasks SET is_closed = TRUE WHERE id = $1 AND NOT is_closed RETURNING id",
            task_id,
        )
        if not task:
            return None  # allaqachon tekshirilgan
        # Topshirgan (tekshiruvda yoki qabul qilingan) va uzri qabul qilinganlar jarimalanmaydi.
        rows = await con.fetch(
            """
            SELECT u.user_id, u.username, u.full_name, u.strikes
              FROM users u
             WHERE u.is_active
               AND NOT EXISTS (SELECT 1 FROM admins a WHERE a.user_id = u.user_id)
               AND NOT EXISTS (SELECT 1 FROM submissions s
                                WHERE s.user_id = u.user_id AND s.task_id = $1
                                  AND s.status IN ('pending', 'approved'))
               AND NOT EXISTS (SELECT 1 FROM excuses e
                                WHERE e.user_id = u.user_id AND e.task_id = $1
                                  AND e.status = 'approved')
             ORDER BY u.full_name
            """,
            task_id,
        )
        out = []
        for r in rows:
            new_strikes = r["strikes"] + 1
            kicked = new_strikes >= limit
            if kicked:
                await con.execute(
                    "UPDATE users SET strikes = $2, is_active = FALSE, kicked_at = $3 WHERE user_id = $1",
                    r["user_id"], new_strikes, now_uz(),
                )
            else:
                await con.execute(
                    "UPDATE users SET strikes = $2 WHERE user_id = $1", r["user_id"], new_strikes
                )
            out.append((r, new_strikes, kicked))
        return out

    result = await db.in_transaction(body)
    if result is None:
        return

    group_id = db.group_id()
    report = []
    for r, strikes, kicked in result:
        who = mention(r["username"], r["full_name"])
        if not kicked:
            report.append(f"⚠️ {who} ({strikes}/{limit})")
            continue
        banned = False
        if group_id:
            try:
                await bot.ban_chat_member(chat_id=group_id, user_id=r["user_id"])
                banned = True
            except Exception as e:
                logger.warning(f"Chiqarishda xatolik ({r['user_id']}): {e}")
        report.append(f"🚫 {who} ({strikes}/{limit} — guruhdan chiqarildi)")
        await _notify_kicked(r, strikes, limit, banned)

    if report:
        text = (
            f"⏰ <b>#{task_id}-vazifa dedlayni tugadi!</b>\n\n"
            "Topshirmaganlar:\n" + "\n".join(report)
        )
    else:
        text = f"🎉 <b>#{task_id}-vazifa dedlayni tugadi!</b> Barcha faol a'zolar vazifani topshirdi!"
    await safe_send(group_id, text)


async def _notify_kicked(row, strikes: int, limit: int, banned: bool) -> None:
    """Chiqarilgan a'zoga va adminlarga xabar (adminda «Qaytarish» tugmasi)."""
    await safe_send(
        row["user_id"],
        f"🚫 Siz {strikes} ta jarima to'plaganingiz uchun MC Club guruhidan chiqarildingiz.\n\n"
        "Qaytish uchun admin bilan bog'laning: admin sizga vazifalar beradi, "
        "ularni bajargach qaytishga ruxsat beradi.",
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Qaytarish", callback_data=f"readmit:{row['user_id']}")
    ]])
    warn = "" if banned else "\n⚠️ Botga ban qilish huquqi berilmagan — a'zoni qo'lda chiqaring."
    await notify_admins(
        f"🚫 <b>{esc(row['full_name'] or '')}</b> ({mention(row['username'], row['full_name'])}) "
        f"jarima limitiga yetdi ({strikes}/{limit}) va chiqarildi.\n"
        f"ID: <code>{row['user_id']}</code>\n"
        "Vazifalarni tenglashtirgach «Qaytarish» tugmasini bosing."
        f"{warn}",
        kb,
    )


# ==========================================================
# Test dedlayni -> natijalarni yopish
# ==========================================================
def schedule_test(test_id: int, deadline: datetime) -> None:
    scheduler.add_job(
        check_test_deadline, "date", run_date=_aware(deadline),
        args=[test_id], id=f"test_{test_id}", replace_existing=True,
    )


async def finalize_partial_results(test_id: int) -> None:
    """Testni boshlab tugatmaganlar (yoki quizga qisman javob berganlar) uchun natija yozadi."""
    total = await db.fetchval("SELECT COUNT(*) FROM test_questions WHERE test_id = $1", test_id)
    if not total:
        return
    rows = await db.fetch(
        """
        SELECT a.user_id,
               COUNT(*) FILTER (WHERE a.is_correct) AS correct,
               MAX(a.answered_at) AS last_at
          FROM test_answers a
         WHERE a.test_id = $1
           AND NOT EXISTS (SELECT 1 FROM test_results r
                            WHERE r.test_id = a.test_id AND r.user_id = a.user_id)
         GROUP BY a.user_id
        """,
        test_id,
    )
    for r in rows:
        percent = r["correct"] * 100 / total
        await db.execute(
            "INSERT INTO test_results (test_id, user_id, status, correct, total, level, submitted_at) "
            "VALUES ($1, $2, 'graded', $3, $4, $5, $6) ON CONFLICT (test_id, user_id) DO NOTHING",
            test_id, r["user_id"], r["correct"], total, rules.level_for_percent(percent), r["last_at"],
        )


async def check_test_deadline(test_id: int) -> None:
    test = await db.fetchrow(
        "UPDATE tests SET is_closed = TRUE WHERE id = $1 AND NOT is_closed RETURNING id, title, kind",
        test_id,
    )
    if not test:
        return

    if test["kind"] == "poll":
        for p in await db.fetch(
            "SELECT chat_id, message_id FROM poll_map WHERE test_id = $1", test_id
        ):
            try:
                await bot.stop_poll(chat_id=p["chat_id"], message_id=p["message_id"])
            except Exception as e:
                logger.debug(f"Quizni to'xtatib bo'lmadi: {e}")

    if test["kind"] in ("bot", "poll"):
        await finalize_partial_results(test_id)
        rows = await db.fetch(
            """
            SELECT u.full_name, r.correct, r.total, r.level
              FROM test_results r JOIN users u ON u.user_id = r.user_id
             WHERE r.test_id = $1 AND r.status = 'graded'
               AND NOT EXISTS (SELECT 1 FROM admins a WHERE a.user_id = r.user_id)
             ORDER BY r.correct DESC, r.submitted_at
            """,
            test_id,
        )
        lines = [
            f"• {esc(r['full_name'] or UNKNOWN)} — {r['correct']}/{r['total']} "
            f"({rules.level_label(r['level'])})"
            for r in rows
        ]
        text = f"⏰ <b>#{test_id}-test yakunlandi!</b> {esc(test['title'])}\n\n"
        text += "\n".join(lines) if lines else "Hech kim qatnashmadi."
    else:
        text = (
            f"⏰ <b>#{test_id}-test dedlayni tugadi!</b> {esc(test['title'])}\n"
            "Natijalar mentorlar tekshiruvidan so'ng haftalik reytingga qo'shiladi."
        )
    await safe_send(db.group_id(), text)


# ==========================================================
# Reja eslatmalari
# ==========================================================
def schedule_plan(plan_id: int, starts_at: datetime, day_sent: bool = False, hour_sent: bool = False) -> None:
    now = now_uz()
    day_at, hour_at = starts_at - timedelta(days=1), starts_at - timedelta(hours=1)
    if not day_sent and not hour_sent and day_at > now:
        scheduler.add_job(
            send_plan_reminder, "date", run_date=_aware(day_at),
            args=[plan_id, "day"], id=f"plan_{plan_id}_day", replace_existing=True,
        )
    if not hour_sent and hour_at > now:
        scheduler.add_job(
            send_plan_reminder, "date", run_date=_aware(hour_at),
            args=[plan_id, "hour"], id=f"plan_{plan_id}_hour", replace_existing=True,
        )


def unschedule_plan(plan_id: int) -> None:
    _remove_job(f"plan_{plan_id}_day")
    _remove_job(f"plan_{plan_id}_hour")


async def send_plan_reminder(plan_id: int, which: str) -> None:
    """which: 'day' (1 kun qoldi) yoki 'hour' (1 soat qoldi). Har biri faqat bir marta yuboriladi."""
    if which == "day":
        plan = await db.fetchrow(
            "UPDATE plans SET day_sent = TRUE WHERE id = $1 AND NOT day_sent AND NOT hour_sent "
            "RETURNING id, kind, title, starts_at",
            plan_id,
        )
        left = "1 kun"
    else:
        plan = await db.fetchrow(
            "UPDATE plans SET hour_sent = TRUE, day_sent = TRUE WHERE id = $1 AND NOT hour_sent "
            "RETURNING id, kind, title, starts_at",
            plan_id,
        )
        left = "1 soat"
    if not plan or plan["starts_at"] <= now_uz():
        return
    await announce(
        f"⏰ <b>ESLATMA:</b> {left} qoldi!\n\n"
        f"{PLAN_KINDS.get(plan['kind'], plan['kind'])}: {esc(plan['title'])}\n"
        f"🕒 {fmt_dt(plan['starts_at'])}"
    )


# ==========================================================
# Dushanba 00:00: o'tgan hafta reytingi + jarimalarni tozalash
# ==========================================================
async def weekly_run() -> None:
    this_monday = monday_of(now_uz())
    last = db.get_setting("last_weekly_run")
    if last == this_monday.isoformat():
        return
    await db.set_setting("last_weekly_run", this_monday.isoformat())

    if last is None:  # birinchi ishga tushish: faqat boshlang'ich sanani yozamiz
        await db.set_setting("strike_period_start", this_monday.isoformat())
        return

    try:
        await rating.post_weekly(this_monday - timedelta(days=7))
    except Exception:
        logger.exception("Haftalik reytingni e'lon qilishda xato")

    _limit, weeks = rules.strike_rule()
    period_start = date.fromisoformat(db.get_setting("strike_period_start", last))
    if (this_monday - period_start).days >= 7 * weeks:
        rows = await db.fetch(
            "UPDATE users SET strikes = 0 WHERE strikes > 0 AND kicked_at IS NULL RETURNING user_id"
        )
        await db.set_setting("strike_period_start", this_monday.isoformat())
        if rows:
            await announce("♻️ <b>Yangi hafta boshlandi!</b> Jarimalar tozalandi — hamma 0 dan boshlaydi.")


# ==========================================================
# Ishga tushirish va o'tkazib yuborilganlarni bajarish
# ==========================================================
async def catch_up() -> None:
    now = now_uz()

    for t in await db.fetch("SELECT id, deadline FROM tasks WHERE NOT is_closed"):
        if t["deadline"] <= now:
            await check_task_deadline(t["id"])
        else:
            schedule_task(t["id"], t["deadline"])

    for t in await db.fetch("SELECT id, deadline FROM tests WHERE NOT is_closed"):
        if t["deadline"] <= now:
            await check_test_deadline(t["id"])
        else:
            schedule_test(t["id"], t["deadline"])

    for p in await db.fetch(
        "SELECT id, starts_at, day_sent, hour_sent FROM plans WHERE starts_at > $1", now
    ):
        hour_at, day_at = p["starts_at"] - timedelta(hours=1), p["starts_at"] - timedelta(days=1)
        if not p["hour_sent"] and now >= hour_at:
            await send_plan_reminder(p["id"], "hour")
        elif not p["day_sent"] and not p["hour_sent"] and now >= day_at:
            await send_plan_reminder(p["id"], "day")
            schedule_plan(p["id"], p["starts_at"], day_sent=True)
        else:
            schedule_plan(p["id"], p["starts_at"], p["day_sent"], p["hour_sent"])

    await weekly_run()


async def setup() -> None:
    scheduler.add_job(
        weekly_run,
        CronTrigger(day_of_week="mon", hour=0, minute=0, timezone=config.TZ),
        id="weekly", replace_existing=True,
    )
    await catch_up()
