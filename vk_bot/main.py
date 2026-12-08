"""Точка входа VK-бота: `python -m vk_bot.main`.

Процесс запускается `entrypoint.py` третьим управляемым ребёнком и живёт на
Groups Long Poll. При SIGTERM/SIGINT цикл останавливается, HTTP-клиент
закрывается.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

from bot import api_client
from bot.config import settings
from vk_bot.bot import VkBot
from vk_bot.config import disabled_reason, load_vk_config
from vk_bot.fsm import Fsm
from vk_bot.longpoll import LongPoll
from vk_bot.profiles import ProfileSync
from vk_bot.scheduler import run_notification_scheduler
from vk_bot.vk_api import VkApi

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("miracle.vk_bot")


def _install_stop_handlers(stop: asyncio.Event) -> None:
    """Остановить Long Poll по SIGTERM/SIGINT, не роняя процесс грубо."""
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(signum, lambda *_args: stop.set())
        except (ValueError, OSError):  # pragma: no cover — не главный поток
            logger.warning("Cannot install handler for signal %s", signum)


async def main() -> None:
    config = load_vk_config()
    reason = disabled_reason(config)
    if reason is not None:
        raise RuntimeError(f"VK bot cannot start: {reason}")

    api = VkApi(config.token, api_version=config.api_version)
    bot = VkBot(
        api=api,
        fsm=Fsm(),
        profiles=ProfileSync(api),
        vk_app_id=config.app_id,
        group_id=config.group_id,
    )
    longpoll = LongPoll(
        api,
        config.group_id,
        on_message=bot.handle_message,
        on_callback=bot.handle_callback,
    )
    stop = asyncio.Event()
    _install_stop_handlers(stop)

    logger.info("Starting VK bot for group %s", config.group_id)
    scheduler_task = asyncio.create_task(
        run_notification_scheduler(
            api,
            api_client,
            settings.notification_poll_interval_seconds,
        )
    )
    try:
        await longpoll.run(stop)
    finally:
        # Планировщик живёт в том же процессе, что и Long Poll: по SIGTERM
        # сначала останавливаем его, потом закрываем HTTP-клиенты.
        scheduler_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await scheduler_task
        await api_client.close_client()
        await api.close()
        logger.info("VK bot stopped")


if __name__ == "__main__":
    asyncio.run(main())
