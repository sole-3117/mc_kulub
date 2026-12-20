"""Umumiy obyektlar: bot, dispatcher, scheduler va logging."""
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("bot.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

# Barcha xabarlar HTML rejimida yuboriladi: foydalanuvchi matnini har doim html.escape qiling!
bot = Bot(
    token=config.BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
)
dp = Dispatcher()

# misfire_grace_time: bot band bo'lib qolsa ham o'tkazib yuborilgan ish 1 soat ichida bajariladi
scheduler = AsyncIOScheduler(
    timezone=config.TZ,
    job_defaults={"misfire_grace_time": 3600, "coalesce": True},
)
