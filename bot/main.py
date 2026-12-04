import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from bot import api_client
from bot.config import settings
from bot.handlers import errors as errors_handlers
from bot.handlers import groups as groups_handlers
from bot.handlers import homework as homework_handlers
from bot.handlers import members as members_handlers
from bot.handlers import menu as menu_handlers
from bot.handlers import notifications as notifications_handlers
from bot.handlers import schedule as schedule_handlers
from bot.handlers import start as start_handlers
from bot.middlewares import ProfileSyncMiddleware
from bot.scheduler import run_notification_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("miracle.bot")

# FSM нужен для онбординга (ожидание инвайт-кода текстом).
dp = Dispatcher(storage=MemoryStorage())

# Роутер ошибок подключается первым: у ошибок отдельный канал (они не
# конкурируют с обычными хендлерами за апдейты), но первым он идёт, чтобы его
# обработчик рассматривался раньше прочих обработчиков ошибок.
dp.include_router(errors_handlers.router)
# Нижнее меню идёт первым среди текстовых хендлеров: нажатие его кнопки
# сбрасывает любой FSM и открывает раздел, а не попадает в обработчик
# состояния (например, в приём ДЗ).
dp.include_router(menu_handlers.router)
# Уведомления (Шаг 24.2a) идут сразу после меню: их FSM-шаг ручного ввода
# времени должен обрабатываться раньше broad-хендлера текста ДЗ.
dp.include_router(notifications_handlers.router)
# Порядок важен: онбординг-команды перехватываются первыми, затем управление
# группой, затем расписание, затем приём ДЗ (у него broad-хендлер свободного
# текста).
dp.include_router(start_handlers.router)
dp.include_router(groups_handlers.router)
dp.include_router(members_handlers.router)
dp.include_router(schedule_handlers.router)
dp.include_router(homework_handlers.router)

# Команды в меню Telegram (кнопка «/»).
BOT_COMMANDS = [
    BotCommand(command="start", description="Начало"),
    BotCommand(command="group", description="Группа и приглашение"),
    BotCommand(command="list", description="Список заданий"),
    BotCommand(command="search", description="Поиск заданий"),
    BotCommand(command="schedule", description="Расписание"),
    BotCommand(command="leave", description="Выйти из группы"),
    BotCommand(command="members", description="Участники и права"),
]


# Фоновая задача рассылки сводок: одна на процесс, живёт между тиками.
_notification_task: asyncio.Task | None = None


async def start_notification_scheduler(bot: Bot) -> None:
    """Запустить фоновый планировщик рассылки при старте поллинга.

    Задача не ждётся: она бесконечная, а polling должен начаться сразу.
    """
    global _notification_task
    interval = settings.notification_poll_interval_seconds
    _notification_task = asyncio.create_task(
        run_notification_scheduler(bot, api_client, interval)
    )
    logger.info("Notification scheduler started (interval=%s s)", interval)


async def stop_notification_scheduler() -> None:
    """Остановить фоновую задачу и дождаться её отмены."""
    global _notification_task
    task = _notification_task
    _notification_task = None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def setup_bot_commands(bot: Bot) -> None:
    """Опубликовать список команд бота — только для личных чатов."""
    await bot.set_my_commands(BOT_COMMANDS, scope=BotCommandScopeAllPrivateChats())


# Фоновая рассылка сводок: старт вместе с поллингом, отмена при остановке.
dp.startup.register(start_notification_scheduler)
dp.shutdown.register(stop_notification_scheduler)


# Синхронизация профиля: один экземпляр на процесс, кэш живёт между
# апдейтами. Подключается в `main()` перед поллингом, а не на импорте
# модуля, чтобы тесты хендлеров не делали сетевых вызовов через общий `dp`.
profile_sync = ProfileSyncMiddleware()
_profile_sync_registered = False


def setup_profile_sync() -> None:
    """Подключить middleware профиля к сообщениям и callback-кнопкам."""
    global _profile_sync_registered
    if _profile_sync_registered:
        return
    dp.message.outer_middleware(profile_sync)
    dp.callback_query.outer_middleware(profile_sync)
    _profile_sync_registered = True


async def main() -> None:
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    bot = Bot(token=settings.telegram_bot_token)
    try:
        me = await bot.get_me()
        logger.info("Starting Miracle bot as @%s", me.username)

        if await api_client.ping_backend():
            logger.info("Backend is reachable at %s", settings.backend_url)
        else:
            # Не падаем: бэкенд может подняться позже, а конкретный запрос
            # ответит пользователю понятной ошибкой.
            logger.warning(
                "Backend at %s is not reachable; will retry on demand",
                settings.backend_url,
            )

        await setup_bot_commands(bot)
        setup_profile_sync()
        # bot_username прокидывается в хендлеры для сборки deep-link ссылок.
        await dp.start_polling(
            bot,
            bot_username=me.username,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        # Останавливаем общий httpx-клиент бэкенда и сессию Telegram.
        await api_client.close_client()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
