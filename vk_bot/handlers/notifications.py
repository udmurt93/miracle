"""Раздел «Уведомления» — точка расширения для Шага 27.4."""

from __future__ import annotations

from vk_bot import formatting
from vk_bot.keyboards import BTN_NOTIFICATIONS


async def handle_notifications(bot, message) -> None:
    await bot.send_main_menu(
        message.peer_id, formatting.section_stub(BTN_NOTIFICATIONS)
    )


__all__ = ["handle_notifications"]
