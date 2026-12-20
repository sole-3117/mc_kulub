"""MC Club Nazoratchi Boti v2 — ishga tushirish fayli.

Ishga tushirish:  python bot.py
Kerakli muhit o'zgaruvchilari: BOT_TOKEN, OWNER_ID, DATABASE_URL (README'ga qarang).
"""
import asyncio
import logging
import time

from aiohttp import web
from aiogram.types import ErrorEvent

import config
import db
import jobs
from handlers import members, panel, plans, tasks, tests
from loader import bot, dp, scheduler

logger = logging.getLogger("mc_club")
STARTED_AT = time.time()


@dp.error()
async def global_error_handler(event: ErrorEvent):
    logger.exception(f"Global xatolik: {event.exception}")
    return True


# ----------------------------------------------------------
# Health-check (Render / UptimeRobot / cron-job.org uchun)
# ----------------------------------------------------------
async def health_check(request: web.Request) -> web.Response:
    return web.Response(text=f"MC Club Nazoratchi Bot ishlayapti ({int(time.time() - STARTED_AT)} soniya)")


async def start_web_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", health_check)
    app.router.add_get("/health", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    logger.info(f"Web-port ochildi: {config.PORT}")
    return runner


async def main() -> None:
    # Web-server birinchi ochiladi: hosting port tekshiruvidan o'tishi uchun
    runner = await start_web_server()
    await db.init()

    # Handlerlar tartibi muhim: panel (/start) -> vazifa -> test -> reja -> a'zolar
    dp.include_routers(panel.router, tasks.router, tests.router, plans.router, members.router)

    scheduler.start()
    await jobs.setup()

    # Bot tokeni to'g'riligini erta tekshiramiz va eski webhookni o'chiramiz
    me = await bot.get_me()
    await bot.delete_webhook(drop_pending_updates=False)
    logger.info(f"Bot @{me.username} ishga tushdi")

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler.shutdown(wait=False)
        await db.close()
        await bot.session.close()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot to'xtatildi.")
