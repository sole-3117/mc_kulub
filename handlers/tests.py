"""Testlar (vazifalardan alohida). Admin test turini tanlaydi:

  🔗 link — tashqi havola (Google Form va h.k.): a'zo natijasini `#test` bilan yuboradi, mentor daraja beradi.
  🤖 bot  — bot ichida savol-javob: bot o'zi tekshiradi va foiz bo'yicha daraja beradi.
  📊 poll — guruhga Telegram quiz (poll) yuboriladi: dedlaynda natijalar avtomatik hisoblanadi.

Testlar uchun jarima yo'q; natijalar haftalik reytingga ball bo'lib qo'shiladi.
"""
import asyncio
import logging
import re

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.methods import SendPoll
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import jobs
import queries
import rules
from handlers.tasks import review_keyboard
from loader import bot
from utils import DT_HINT, announce, esc, fmt_dt, is_admin, now_uz, parse_dt, safe_send

router = Router(name="tests")
logger = logging.getLogger(__name__)

TEST_TAG = re.compile(r"#test(?![A-Za-z_])\s*(\d+)?", re.IGNORECASE)
LETTERS = "ABCDEFGHIJ"
NEW_QUIZ_API = "correct_option_ids" in SendPoll.model_fields

KIND_TITLES = {
    "link": "🔗 Tashqi havola",
    "bot": "🤖 Bot ichida",
    "poll": "📊 Guruhda quiz",
}

QUESTIONS_HELP = (
    "Savollarni bitta xabarda yuboring (savollar orasida bo'sh qator qoldiring):\n\n"
    "<pre>1. Python'da ro'yxat qaysi qavs bilan yoziladi?\n"
    "A) ()\n"
    "B) []\n"
    "C) {}\n"
    "Javob: B\n\n"
    "2. Ikkinchi savol matni\n"
    "A) variant\n"
    "B) variant\n"
    "Javob: A</pre>\n"
    "Har savolda 2–10 ta variant (A–J) va «Javob: harf» qatori bo'lishi kerak."
)


class TestCreation(StatesGroup):
    waiting_title = State()
    waiting_link = State()
    waiting_questions = State()
    waiting_deadline = State()


# ==========================================================
# Savollarni o'qish
# ==========================================================
_OPTION_RE = re.compile(r"^\s*([A-Ja-j])\s*[\)\.\:\-]\s*(.+?)\s*$")
_ANSWER_RE = re.compile(r"^\s*(?:javob|to.?g.?ri(?:\s+javob)?|answer)\s*[:\-=]?\s*([A-Ja-j])\s*$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^\s*\d+\s*[\.\)]\s*")


def parse_questions(text: str, poll: bool = False) -> list[dict]:
    """Matndan savollar ro'yxatini ajratadi. Xato bo'lsa ValueError (o'zbekcha tushuntirish bilan)."""
    blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    if not blocks:
        raise ValueError("Savollar topilmadi.")
    max_questions = 20 if poll else 50
    if len(blocks) > max_questions:
        raise ValueError(f"Savollar juda ko'p (ko'pi bilan {max_questions} ta).")

    result = []
    for n, block in enumerate(blocks, start=1):
        question_lines: list[str] = []
        options: list[tuple[str, str]] = []
        answer = None
        for raw in block.split("\n"):
            line = raw.strip()
            if not line:
                continue
            if not question_lines:  # blokning birinchi qatori har doim savol matni
                question_lines.append(_NUMBER_RE.sub("", line))
                continue
            ans_m, opt_m = _ANSWER_RE.match(line), _OPTION_RE.match(line)
            if ans_m:
                answer = ans_m.group(1).upper()
            elif opt_m and answer is None:
                options.append((opt_m.group(1).upper(), opt_m.group(2)))
            elif not options and answer is None:
                question_lines.append(line)  # savolning davomi
            else:
                raise ValueError(f"{n}-savol: tushunarsiz qator: «{line}»")

        question = " ".join(question_lines).strip()
        if not question:
            raise ValueError(f"{n}-savol: savol matni yo'q.")
        if not 2 <= len(options) <= 10:
            raise ValueError(f"{n}-savol: 2 dan 10 gacha variant (A–J) bo'lishi kerak.")
        if [letter for letter, _ in options] != list(LETTERS[: len(options)]):
            raise ValueError(f"{n}-savol: variantlar A, B, C... tartibida bo'lishi kerak.")
        if answer is None:
            raise ValueError(f"{n}-savol: «Javob: B» kabi to'g'ri javob qatori yo'q.")
        if answer not in LETTERS[: len(options)]:
            raise ValueError(f"{n}-savol: to'g'ri javob ({answer}) variantlar orasida yo'q.")
        if poll:
            if len(question) > 280:
                raise ValueError(f"{n}-savol: quiz uchun savol 280 belgidan oshmasligi kerak.")
            if any(len(text_) > 100 for _, text_ in options):
                raise ValueError(f"{n}-savol: quiz variantlari 100 belgidan oshmasligi kerak.")
        result.append({
            "question": question,
            "options": [text_ for _, text_ in options],
            "correct": LETTERS.index(answer),
        })
    return result


# ==========================================================
# Yangi test e'lon qilish (admin)
# ==========================================================
async def begin_test_creation(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{KIND_TITLES['link']} (Google Form va h.k.)", callback_data="tkind:link")],
        [InlineKeyboardButton(text=f"{KIND_TITLES['bot']} (savol-javob)", callback_data="tkind:bot")],
        [InlineKeyboardButton(text=f"{KIND_TITLES['poll']} (Telegram quiz)", callback_data="tkind:poll")],
    ])
    await message.answer("🧪 Test qanday o'tkaziladi?", reply_markup=kb)


@router.message(Command("new_test"))
async def cmd_new_test(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        return await message.reply("ℹ️ Bu buyruqni botning shaxsiy chatida yozing.")
    if not db.group_id():
        return await message.answer(
            "❌ Avval guruh ichida <code>/set_group</code> buyrug'ini yozib guruhni ulang!"
        )
    await begin_test_creation(message, state)


@router.callback_query(F.data.startswith("tkind:"))
async def choose_kind(call: types.CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Ruxsat yo'q!", show_alert=True)
    kind = call.data.split(":", 1)[1]
    if kind not in KIND_TITLES:
        return await call.answer()
    await state.update_data(kind=kind)
    await state.set_state(TestCreation.waiting_title)
    await call.message.answer(f"{KIND_TITLES[kind]}. Test nomi yoki tavsifini yuboring:")
    await call.answer()


@router.message(TestCreation.waiting_title, F.text, ~F.text.startswith("/"))
async def process_title(message: types.Message, state: FSMContext):
    await state.update_data(title=message.text.strip())
    data = await state.get_data()
    if data["kind"] == "link":
        await state.set_state(TestCreation.waiting_link)
        await message.answer("🔗 Test havolasini yuboring:")
    else:
        await state.set_state(TestCreation.waiting_questions)
        await message.answer(QUESTIONS_HELP)


@router.message(TestCreation.waiting_link, F.text, ~F.text.startswith("/"))
async def process_link(message: types.Message, state: FSMContext):
    await state.update_data(link=message.text.strip())
    await ask_deadline(message, state)


@router.message(TestCreation.waiting_questions, F.text, ~F.text.startswith("/"))
async def process_questions(message: types.Message, state: FSMContext):
    data = await state.get_data()
    try:
        questions = parse_questions(message.text, poll=data["kind"] == "poll")
    except ValueError as e:
        return await message.answer(f"❌ {esc(str(e))}\n\nTuzatib, savollarni qaytadan yuboring.")
    await state.update_data(questions=questions)
    await message.answer(f"✅ {len(questions)} ta savol o'qildi.")
    await ask_deadline(message, state)


async def ask_deadline(message: types.Message, state: FSMContext) -> None:
    await state.set_state(TestCreation.waiting_deadline)
    await message.answer(
        "⏰ Dedlayn vaqtini kiriting (O'zbekiston vaqti bilan).\n"
        f"Hozirgi vaqt: <code>{fmt_dt(now_uz())}</code>\n"
        f"Format: <code>{DT_HINT}</code>"
    )


@router.message(TestCreation.waiting_deadline, F.text, ~F.text.startswith("/"))
async def process_deadline(message: types.Message, state: FSMContext):
    deadline = parse_dt(message.text)
    if not deadline:
        return await message.answer(f"❌ Format xato! Namuna: <code>{fmt_dt(now_uz())}</code>")
    if deadline <= now_uz():
        return await message.answer("❌ Dedlayn vaqti hozirgi vaqtdan keyin bo'lishi kerak!")

    data = await state.get_data()
    kind, title = data["kind"], data["title"]
    questions = data.get("questions", [])

    async def body(con):
        test_id = await con.fetchval(
            "INSERT INTO tests (title, kind, link, deadline) VALUES ($1, $2, $3, $4) RETURNING id",
            title, kind, data.get("link"), deadline,
        )
        for i, q in enumerate(questions):
            await con.execute(
                "INSERT INTO test_questions (test_id, idx, question, options, correct) "
                "VALUES ($1, $2, $3, $4, $5)",
                test_id, i, q["question"], q["options"], q["correct"],
            )
        return test_id

    test_id = await db.in_transaction(body)
    jobs.schedule_test(test_id, deadline)
    await state.clear()

    head = (
        f"🧪 <b>YANGI TEST (#{test_id})</b>\n\n"
        f"📋 {esc(title)}\n"
        f"⏳ <b>Dedlayn:</b> {fmt_dt(deadline)}\n\n"
    )
    markup = None
    if kind == "link":
        text = head + (
            f"🔗 <b>Havola:</b> {esc(data['link'])}\n\n"
            f"📤 <i>Topshirgach natijangizni (skrinshot yoki fayl) <b>#test {test_id}</b> "
            "xeshtegi bilan yuboring.</i>"
        )
    elif kind == "bot":
        username = (await bot.me()).username
        text = head + (
            f"🤖 Test bot ichida: {len(questions)} ta savol. Boshlash uchun tugmani bosing "
            "(bot sizga shaxsiy yozadi)."
        )
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="▶️ Testni boshlash", url=f"https://t.me/{username}?start=test_{test_id}")
        ]])
    else:
        text = head + (
            f"📊 Guruhga {len(questions)} ta quiz-savol yuboriladi. Javob bering — "
            "natija dedlaynda avtomatik hisoblanadi."
        )

    await announce(text, markup)
    if kind == "poll":
        await send_quiz_polls(test_id, questions)
    await message.answer(f"✅ #{test_id}-test e'lon qilindi va dedlayn taymeri o'rnatildi!")


async def send_quiz_polls(test_id: int, questions: list[dict]) -> None:
    """Quiz-savollarni guruhga yuboradi (kanalda quiz anonim bo'ladi, shuning uchun faqat guruhga)."""
    group_id = db.group_id()
    for i, q in enumerate(questions):
        # Yangi Bot API `correct_option_ids` talab qiladi, eski aiogram esa faqat `correct_option_id` biladi
        correct = {"correct_option_ids": [q["correct"]]} if NEW_QUIZ_API else {"correct_option_id": q["correct"]}
        try:
            msg = await bot.send_poll(
                chat_id=group_id,
                question=f"{i + 1}/{len(questions)}. {q['question']}",
                options=q["options"],
                type="quiz",
                is_anonymous=False,
                **correct,
            )
        except Exception as e:
            logger.warning(f"Quiz yuborib bo'lmadi (#{test_id}, {i + 1}-savol): {e}")
            await safe_send(config.OWNER_ID, f"⚠️ #{test_id}-test, {i + 1}-quizni yuborib bo'lmadi: {esc(str(e))}")
            continue
        await db.execute(
            "INSERT INTO poll_map (poll_id, test_id, idx, chat_id, message_id) VALUES ($1, $2, $3, $4, $5)",
            msg.poll.id, test_id, i, group_id, msg.message_id,
        )
        await asyncio.sleep(0.5)


# ==========================================================
# Havola orqali test: #test bilan topshirish va mentor baholashi
# ==========================================================
def is_test_submission(message: types.Message) -> bool:
    return bool(TEST_TAG.search(message.text or message.caption or ""))


@router.message(StateFilter(None), is_test_submission)
async def handle_test_submission(message: types.Message):
    user = message.from_user
    if not user or user.is_bot:
        return
    in_group = message.chat.id == db.group_id()
    if message.chat.type != "private" and not in_group:
        return

    match = TEST_TAG.search(message.text or message.caption or "")
    test, error = await queries.pick_open_link_test(int(match.group(1)) if match.group(1) else None)
    if error:
        return await message.reply(error)

    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await message.reply("🚫 Siz guruhdan chiqarilgansiz. Qaytish uchun admin bilan bog'laning.")
    await db.upsert_user(user)

    test_id = test["id"]
    existing = await db.fetchrow(
        "SELECT status FROM test_results WHERE test_id = $1 AND user_id = $2", test_id, user.id
    )
    if existing and existing["status"] == "graded":
        return await message.reply(f"✅ #{test_id}-test natijangiz allaqachon qabul qilingan.")

    await db.execute(
        """
        INSERT INTO test_results (test_id, user_id, status, submitted_at)
        VALUES ($1, $2, 'pending', $3)
        ON CONFLICT (test_id, user_id) DO UPDATE SET
            submitted_at = CASE WHEN test_results.status = 'rejected'
                                THEN EXCLUDED.submitted_at ELSE test_results.submitted_at END,
            status = 'pending', level = NULL
        """,
        test_id, user.id, now_uz(),
    )

    kb = review_keyboard("tst", test_id, user.id)
    name = esc(user.full_name)
    if in_group:
        await message.reply(
            f"📥 <b>{name}</b> #{test_id}-test natijasini tekshiruvga yubordi.\nMentorlar baholashi kutilmoqda:",
            reply_markup=kb,
        )
    else:
        try:
            await message.forward(chat_id=config.OWNER_ID)
        except Exception:
            pass
        await safe_send(
            config.OWNER_ID,
            f"📥 <b>{name}</b> (@{esc(user.username or 'yoq')}) #{test_id}-test natijasini bot orqali yubordi:",
            kb,
        )
        await message.reply("✅ Natijangiz mentorlarga yuborildi. Tekshiruv natijasini kuting!")


@router.callback_query(F.data.startswith("tst:"))
async def review_test(call: types.CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("❌ Faqat mentorlar baholay oladi!", show_alert=True)

    _, test_id_str, user_id_str, verdict = call.data.split(":")
    test_id, user_id = int(test_id_str), int(user_id_str)
    if verdict == "no":
        status, level = "rejected", None
    elif verdict in rules.POINTS:
        status, level = "graded", verdict
    else:
        return await call.answer("❌ Noma'lum tugma", show_alert=True)

    updated = await db.fetchval(
        "UPDATE test_results SET status = $3, level = $4 WHERE test_id = $1 AND user_id = $2 RETURNING 1",
        test_id, user_id, status, level,
    )
    if not updated:
        return await call.answer("❌ Natija topilmadi.", show_alert=True)

    mentor = esc(call.from_user.full_name)
    base = esc(call.message.text or call.message.caption or "Test")
    if status == "graded":
        result = f"✅ <b>Baholandi: {rules.level_label(level)}</b> (Mentor: {mentor})"
        await safe_send(user_id, f"🎉 #{test_id}-test natijangiz baholandi: {rules.level_label(level)}")
    else:
        result = f"❌ <b>Qaytarildi</b> (Mentor: {mentor})"
        await safe_send(
            user_id,
            f"⚠️ #{test_id}-test natijangiz qaytarildi. Qayta yuboring (<b>#test {test_id}</b>)!",
        )
    try:
        await call.message.edit_text(f"{base}\n\n{result}")
    except TelegramBadRequest:
        pass
    await call.answer("Baholandi!")


# ==========================================================
# Bot ichidagi test (deep link: /start test_5)
# ==========================================================
def question_view(test, q, idx: int, total: int) -> tuple[str, InlineKeyboardMarkup]:
    options = "\n".join(f"<b>{LETTERS[i]})</b> {esc(o)}" for i, o in enumerate(q["options"]))
    text = (
        f"🧪 <b>{esc(test['title'])}</b>\n\n"
        f"❓ <b>Savol {idx + 1}/{total}</b>\n\n{esc(q['question'])}\n\n{options}"
    )
    buttons = [
        InlineKeyboardButton(text=LETTERS[i], callback_data=f"tq:{test['id']}:{idx}:{i}")
        for i in range(len(q["options"]))
    ]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def finish_bot_test(test_id: int, user_id: int) -> tuple[int, int, str]:
    total = await db.fetchval("SELECT COUNT(*) FROM test_questions WHERE test_id = $1", test_id)
    correct = await db.fetchval(
        "SELECT COUNT(*) FROM test_answers WHERE test_id = $1 AND user_id = $2 AND is_correct",
        test_id, user_id,
    )
    level = rules.level_for_percent(correct * 100 / total)
    await db.execute(
        "INSERT INTO test_results (test_id, user_id, status, correct, total, level, submitted_at) "
        "VALUES ($1, $2, 'graded', $3, $4, $5, $6) ON CONFLICT (test_id, user_id) DO NOTHING",
        test_id, user_id, correct, total, level, now_uz(),
    )
    return correct, total, level


async def begin_test(message: types.Message, test_id: int) -> None:
    """Deep link orqali testni boshlaydi yoki davom ettiradi."""
    user = message.from_user
    test = await db.fetchrow("SELECT id, title, kind, deadline, is_closed FROM tests WHERE id = $1", test_id)
    if not test or test["kind"] != "bot":
        return await message.answer("❌ Bunday test topilmadi.")
    if test["is_closed"] or test["deadline"] <= now_uz():
        return await message.answer(f"⏰ #{test_id}-testning dedlayni tugagan.")

    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await message.answer("🚫 Siz guruhdan chiqarilgansiz. Qaytish uchun admin bilan bog'laning.")
    await db.upsert_user(user)

    result = await db.fetchrow(
        "SELECT correct, total, level FROM test_results WHERE test_id = $1 AND user_id = $2",
        test_id, user.id,
    )
    if result:
        return await message.answer(
            f"✅ Siz bu testni topshirgansiz: {result['correct']}/{result['total']} — "
            f"{rules.level_label(result['level'])}"
        )

    idx = await db.fetchval(
        "SELECT COUNT(*) FROM test_answers WHERE test_id = $1 AND user_id = $2", test_id, user.id
    )
    total = await db.fetchval("SELECT COUNT(*) FROM test_questions WHERE test_id = $1", test_id)
    q = await db.fetchrow(
        "SELECT question, options FROM test_questions WHERE test_id = $1 AND idx = $2", test_id, idx
    )
    if not q:
        return await message.answer("❌ Test savollari topilmadi.")
    text, kb = question_view(test, q, idx, total)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("tq:"))
async def on_test_answer(call: types.CallbackQuery):
    _, test_id_str, idx_str, opt_str = call.data.split(":")
    test_id, idx, opt = int(test_id_str), int(idx_str), int(opt_str)
    user = call.from_user

    test = await db.fetchrow("SELECT id, title, kind, deadline, is_closed FROM tests WHERE id = $1", test_id)
    if not test or test["kind"] != "bot":
        return await call.answer("❌ Test topilmadi.", show_alert=True)
    if test["is_closed"] or test["deadline"] <= now_uz():
        return await call.answer("⏰ Dedlayn tugagan.", show_alert=True)
    known = await db.get_user(user.id)
    if known and known["kicked_at"]:
        return await call.answer("🚫 Siz guruhdan chiqarilgansiz. Admin bilan bog'laning.", show_alert=True)

    answered = await db.fetchval(
        "SELECT COUNT(*) FROM test_answers WHERE test_id = $1 AND user_id = $2", test_id, user.id
    )
    if idx != answered:
        return await call.answer("Bu savolga allaqachon javob berilgan.")

    q = await db.fetchrow(
        "SELECT question, options, correct FROM test_questions WHERE test_id = $1 AND idx = $2", test_id, idx
    )
    if not q or not 0 <= opt < len(q["options"]):
        return await call.answer("❌ Noto'g'ri tanlov.", show_alert=True)

    inserted = await db.fetchval(
        "INSERT INTO test_answers (test_id, user_id, idx, option, is_correct, answered_at) "
        "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING RETURNING 1",
        test_id, user.id, idx, opt, opt == q["correct"], now_uz(),
    )
    if not inserted:
        return await call.answer()

    total = await db.fetchval("SELECT COUNT(*) FROM test_questions WHERE test_id = $1", test_id)
    try:
        if idx + 1 < total:
            nxt = await db.fetchrow(
                "SELECT question, options FROM test_questions WHERE test_id = $1 AND idx = $2",
                test_id, idx + 1,
            )
            text, kb = question_view(test, nxt, idx + 1, total)
            await call.message.edit_text(text, reply_markup=kb)
        else:
            correct, total, level = await finish_bot_test(test_id, user.id)
            await call.message.edit_text(
                f"✅ <b>Test yakunlandi!</b>\n\n"
                f"Natija: <b>{correct}/{total}</b> ({round(correct * 100 / total)}%)\n"
                f"Daraja: {rules.level_label(level)}"
            )
    except TelegramBadRequest:
        pass
    await call.answer()


# ==========================================================
# Quiz (poll) javoblari
# ==========================================================
@router.poll_answer()
async def on_poll_answer(answer: types.PollAnswer):
    if not answer.user or not answer.option_ids:  # anonim ovoz yoki ovoz qaytarib olingan
        return
    row = await db.fetchrow(
        """
        SELECT pm.test_id, pm.idx, q.correct, t.is_closed, t.deadline
          FROM poll_map pm
          JOIN test_questions q ON q.test_id = pm.test_id AND q.idx = pm.idx
          JOIN tests t ON t.id = pm.test_id
         WHERE pm.poll_id = $1
        """,
        answer.poll_id,
    )
    if not row or row["is_closed"] or row["deadline"] <= now_uz():
        return
    known = await db.get_user(answer.user.id)
    if known and known["kicked_at"]:
        return
    await db.upsert_user(answer.user)
    await db.execute(
        "INSERT INTO test_answers (test_id, user_id, idx, option, is_correct, answered_at) "
        "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING",
        row["test_id"], answer.user.id, row["idx"], answer.option_ids[0],
        answer.option_ids[0] == row["correct"], now_uz(),
    )
