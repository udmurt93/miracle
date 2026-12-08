"""Раздел «Задания» — точка расширения для Шага 27.4."""

from __future__ import annotations

from vk_bot import formatting
from vk_bot.keyboards import BTN_ADD_HOMEWORK, BTN_HOMEWORK


async def handle_homework(bot, message) -> None:
    await bot.send_main_menu(
        message.peer_id, formatting.section_stub(BTN_HOMEWORK)
    )


async def handle_add_homework(bot, message) -> None:
    await bot.send_main_menu(
        message.peer_id, formatting.section_stub(BTN_ADD_HOMEWORK)
    )


__all__ = ["handle_add_homework", "handle_homework"]
