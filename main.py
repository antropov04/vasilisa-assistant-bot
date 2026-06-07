import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError

from config import BOT_TOKEN
from db.database import init_db
from handlers.ai_chat import router as ai_chat_router
from handlers.finance import router as finance_router
from handlers.start import router as start_router
from handlers.tasks import router as tasks_router
from handlers.voice import router as voice_router
from handlers.receipt import router as receipt_router
from scheduler.jobs import setup_scheduler
from security.middleware import AuthMiddleware

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class RetrySession(AiohttpSession):
    async def make_request(self, bot, method, timeout=None):
        last_exc = None
        for attempt in range(3):
            try:
                return await super().make_request(bot, method, timeout)
            except (TelegramNetworkError, asyncio.TimeoutError) as e:
                last_exc = e
                if attempt < 2:
                    wait = 2 ** attempt
                    logging.warning(
                        f"Сетевой сбой при отправке ({type(e).__name__}), "
                        f"попытка {attempt + 1}/3, повтор через {wait}с"
                    )
                    await asyncio.sleep(wait)
                    continue
                logging.error(f"Отправка провалилась после 3 попыток: {type(e).__name__}")
                raise
        raise last_exc


async def main() -> None:
    await init_db()

    session = RetrySession(timeout=15)
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        session=session,
    )

    scheduler = await setup_scheduler(bot)

    dp = Dispatcher()

    dp.update.middleware.register(AuthMiddleware())

    # Порядок важен: точные совпадения и Redis-флаги — раньше intent-фильтров
    dp.include_router(start_router)
    dp.include_router(voice_router)
    dp.include_router(tasks_router)
    dp.include_router(finance_router)
    dp.include_router(receipt_router)
    dp.include_router(ai_chat_router)

    logger.info("Бот запускается...")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), scheduler=scheduler)
    finally:
        scheduler.shutdown()
        logger.info("Scheduler остановлен.")
        await bot.session.close()
        logger.info("Бот остановлен.")


if __name__ == "__main__":
    asyncio.run(main())
