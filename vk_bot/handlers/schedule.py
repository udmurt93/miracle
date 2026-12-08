"""Раздел «Расписание» — точка расширения для Шага 27.4."""

from __future__ import annotations

from vk_bot import formatting
from vk_bot.keyboards import BTN_SCHEDULE


async def handle_schedule(bot, message) -> None:
    await bot.send_main_menu(
        message.peer_id, formatting.section_stub(BTN_SCHEDULE)
    )


__all__ = ["handle_schedule"]
