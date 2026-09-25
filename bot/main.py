import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

from bot.config import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("miracle.bot")

dp = Dispatcher()


@dp.message(CommandStart())
async def handle_start(message: Message) -> None:
    await message.answer("Miracle bot запущен")


async def main() -> None:
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    bot = Bot(token=settings.telegram_bot_token)
    logger.info("Starting Miracle bot")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
