"""Haftalik reyting: ball hisoblash, o'rinlarga bo'lish va matn tayyorlash.

Qoidalar:
  • Haftaga shu hafta ichida dedlayni tushgan vazifa va testlar kiradi (dushanba 00:00 — yakshanba 23:59).
  • Ball: A'lo = 3, Yaxshi = 2, Qoniqarli = 1, bajarmagan / talabga javob bermaydi = 0.
  • O'rin haftalik jami ballga qarab aniqlanadi; ball teng bo'lganlar bir o'rinda turadi.
  • Bir o'rin ichida kim ishini birinchi tugatgan bo'lsa, o'sha yuqorida ko'rinadi.
"""
import logging
from datetime import date, datetime, time, timedelta

import db
import rules
from utils import announce, esc, monday_of, now_uz, week_range_text

logger = logging.getLogger(__name__)

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _name(member) -> str:
    return esc(member["full_name"] or "Noma'lum")


def rank_scores(scores: dict[int, tuple[int, datetime | None]]) -> list[tuple[int, int, list[int]]]:
    """scores: {user_id: (jami_ball, oxirgi_topshirish_vaqti)}.
    Qaytaradi: [(o'rin, ball, [user_id, ...]), ...] — faqat ball > 0 bo'lganlar."""
    ranked = sorted(
        ((uid, pts, fin) for uid, (pts, fin) in scores.items() if pts > 0),
        key=lambda x: (-x[1], x[2] or datetime.max),
    )
    places: list[tuple[int, int, list[int]]] = []
    for uid, pts, _ in ranked:
        if places and places[-1][1] == pts:
            places[-1][2].append(uid)
        else:
            places.append((len(places) + 1, pts, [uid]))
    return places


async def collect_week(monday: date):
    """Hafta ma'lumotlari: (a'zolar, ballar, shu haftadagi ishlar soni)."""
    start = datetime.combine(monday, time.min)
    end = start + timedelta(days=7)

    members = {
        r["user_id"]: r
        for r in await db.fetch(
            "SELECT user_id, username, full_name FROM users "
            "WHERE is_active AND user_id NOT IN (SELECT user_id FROM admins)"
        )
    }
    rows = await db.fetch(
        """
        SELECT s.user_id, s.level, s.submitted_at
          FROM submissions s JOIN tasks t ON t.id = s.task_id
         WHERE s.status = 'approved' AND t.deadline >= $1 AND t.deadline < $2
        UNION ALL
        SELECT r.user_id, r.level, r.submitted_at
          FROM test_results r JOIN tests t ON t.id = r.test_id
         WHERE r.status = 'graded' AND t.deadline >= $1 AND t.deadline < $2
        """,
        start, end,
    )
    items_due = await db.fetchval(
        "SELECT (SELECT COUNT(*) FROM tasks WHERE deadline >= $1 AND deadline < $2) "
        "     + (SELECT COUNT(*) FROM tests WHERE deadline >= $1 AND deadline < $2)",
        start, end,
    )

    scores: dict[int, tuple[int, datetime | None]] = {}
    for r in rows:
        if r["user_id"] not in members:
            continue
        pts, fin = scores.get(r["user_id"], (0, None))
        pts += rules.POINTS.get(r["level"], 0)
        if fin is None or r["submitted_at"] > fin:
            fin = r["submitted_at"]
        scores[r["user_id"]] = (pts, fin)
    return members, scores, items_due


async def week_text(monday: date, live: bool = False) -> str | None:
    """Reyting matni. Hafta ichida vazifa/test bo'lmasa None (live=True da tushuntirish matni)."""
    members, scores, items_due = await collect_week(monday)
    if not items_due:
        return "ℹ️ Bu haftada hali vazifa yoki test yo'q." if live else None

    places = rank_scores(scores)
    title = "🏆 <b>Joriy hafta reytingi</b>" if live else "🏆 <b>Haftalik reyting</b>"
    lines = [f"{title} ({week_range_text(monday)})", f"📌 Shu haftadagi ishlar: {items_due} ta\n"]

    if not places:
        lines.append("Hozircha hech kim ball olmagan.")
    for place, pts, user_ids in places:
        icon = MEDALS.get(place, "▫️")
        lines.append(f"{icon} <b>{place}-o'rin</b> — {pts} ball")
        for uid in user_ids:
            lines.append(f"   • {_name(members[uid])}")

    zero = [m for uid, m in members.items() if uid not in scores or scores[uid][0] == 0]
    if zero:
        label = "⏳ Hali ball olmaganlar" if live else "❌ Talabga javob bermaydi (0 ball)"
        names = ", ".join(_name(m) for m in zero)
        lines.append(f"\n{label}:\n{names}")

    lines.append("\n🌟 A'lo = 3 · 👍 Yaxshi = 2 · 🆗 Qoniqarli = 1")
    return "\n".join(lines)


async def post_weekly(monday: date) -> None:
    """O'tgan haftaning reytingini guruh (va kanal)ga e'lon qiladi."""
    text = await week_text(monday, live=False)
    if text:
        await announce(text)
    else:
        logger.info(f"{monday} haftasida vazifa/test bo'lmagan — reyting e'lon qilinmadi")


def current_week_monday() -> date:
    return monday_of(now_uz())
