import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import settings
from bot.handlers import homework as homework_handlers
from bot.handlers import members as members_handlers
from bot.handlers import start as start_handlers

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("miracle.bot")

# FSM нужен для онбординга (ожидание инвайт-кода текстом).
dp = Dispatcher(storage=MemoryStorage())
dp.include_router(start_handlers.router)
dp.include_router(homework_handlers.router)
# Управление группой: команда /members и колбэки прав/политики.
dp.include_router(members_handlers.router)


async def main() -> None:
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    bot = Bot(token=settings.telegram_bot_token)
    me = await bot.get_me()
    logger.info("Starting Miracle bot as @%s", me.username)
    # bot_username прокидывается в хендлеры для сборки deep-link ссылок.
    await dp.start_polling(bot, bot_username=me.username)


if __name__ == "__main__":
    asyncio.run(main())
