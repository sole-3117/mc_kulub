"""Bir nechta joyda ishlatiladigan umumiy so'rovlar."""
import db
from utils import esc, fmt_dt, now_uz, short


# ----------------------------------------------------------
# Vazifalar
# ----------------------------------------------------------
async def open_tasks():
    """Dedlayni hali o'tmagan vazifalar (eng yaqin dedlayn birinchi)."""
    return await db.fetch(
        "SELECT id, title, doc_url, deadline FROM tasks "
        "WHERE NOT is_closed AND deadline > $1 ORDER BY deadline, id",
        now_uz(),
    )


async def latest_open_task():
    return await db.fetchrow(
        "SELECT id, title, doc_url, deadline FROM tasks "
        "WHERE NOT is_closed AND deadline > $1 ORDER BY id DESC LIMIT 1",
        now_uz(),
    )


async def pick_open_task(task_no: int | None, example: str = "#vazifa {id}"):
    """Qaysi vazifa nazarda tutilganini aniqlaydi. (vazifa, xato_matni) qaytaradi."""
    if task_no is not None:
        task = await db.fetchrow(
            "SELECT id, title, doc_url, deadline, is_closed FROM tasks WHERE id = $1", task_no
        )
        if not task:
            return None, f"❌ #{task_no} raqamli vazifa topilmadi."
        if task["is_closed"] or task["deadline"] <= now_uz():
            return None, f"⏰ #{task_no}-vazifaning dedlayni tugagan."
        return task, None

    tasks = await open_tasks()
    if not tasks:
        return None, "ℹ️ Hozirda faol topshiriq yo'q."
    if len(tasks) == 1:
        return tasks[0], None
    lines = "\n".join(
        f"• <b>#{t['id']}</b> — {esc(short(t['title']))} (dedlayn: {fmt_dt(t['deadline'])})"
        for t in tasks
    )
    return None, (
        "ℹ️ Bir nechta faol vazifa bor. Raqamini ham yozing, masalan: "
        f"<b>{example.format(id=tasks[0]['id'])}</b>\n\n{lines}"
    )


# ----------------------------------------------------------
# Testlar
# ----------------------------------------------------------
async def open_tests():
    return await db.fetch(
        "SELECT id, title, kind, link, deadline FROM tests "
        "WHERE NOT is_closed AND deadline > $1 ORDER BY deadline, id",
        now_uz(),
    )


async def pick_open_link_test(test_no: int | None):
    """Havola orqali o'tkaziladigan (#test bilan topshiriladigan) testni aniqlaydi."""
    if test_no is not None:
        test = await db.fetchrow(
            "SELECT id, title, kind, link, deadline, is_closed FROM tests WHERE id = $1", test_no
        )
        if not test:
            return None, f"❌ #{test_no} raqamli test topilmadi."
        if test["kind"] != "link":
            return None, (
                f"ℹ️ #{test_no}-test #test bilan topshirilmaydi: "
                "uni e'londagi tugma yoki guruhdagi quiz orqali topshiring."
            )
        if test["is_closed"] or test["deadline"] <= now_uz():
            return None, f"⏰ #{test_no}-testning dedlayni tugagan."
        return test, None

    tests = [t for t in await open_tests() if t["kind"] == "link"]
    if not tests:
        return None, "ℹ️ Hozirda #test bilan topshiriladigan faol test yo'q."
    if len(tests) == 1:
        return tests[0], None
    lines = "\n".join(
        f"• <b>#{t['id']}</b> — {esc(short(t['title']))} (dedlayn: {fmt_dt(t['deadline'])})"
        for t in tests
    )
    return None, (
        f"ℹ️ Bir nechta faol test bor. Raqamini ham yozing, masalan: <b>#test {tests[0]['id']}</b>\n\n{lines}"
    )


# ----------------------------------------------------------
# Rejalar
# ----------------------------------------------------------
async def upcoming_plans(limit: int = 20):
    return await db.fetch(
        "SELECT id, kind, title, starts_at FROM plans WHERE starts_at > $1 "
        "ORDER BY starts_at LIMIT $2",
        now_uz(), limit,
    )
