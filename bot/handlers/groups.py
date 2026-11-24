"""Команда /group: статус группы, приглашение и QR-код.

Три способа пригласить участника:
- код (`invite_code`, виден в статусе),
- deep-link `https://t.me/<bot>?start=join_<code>`,
- QR-код этой же ссылки (PNG приходит из бэкенда).
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import format_group_qr_caption, format_group_status
from bot.keyboards import group_keyboard, onboarding_keyboard

logger = logging.getLogger("miracle.bot.groups")

router = Router(name="groups")

NOT_IN_GROUP_TEXT = "Вы не в группе. Создайте её или присоединитесь по коду."


@router.message(Command("group"))
async def handle_group(message: Message, bot_username: str) -> None:
    """Показать статус группы и кнопку QR-кода приглашения."""
    status = await api_client.get_my_group(message.from_user.id)
    if status is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return

    await message.answer(
        format_group_status(status, bot_username),
        parse_mode="HTML",
        reply_markup=group_keyboard(),
    )


@router.callback_query(F.data == "grp:qr")
async def handle_group_qr(callback: CallbackQuery, bot_username: str) -> None:
    """Отправить PNG QR-кода приглашения с подписью (код + ссылка)."""
    status = await api_client.get_my_group(callback.from_user.id)
    if status is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    try:
        qr_png = await api_client.get_group_qr(callback.from_user.id)
    except ApiError as error:
        logger.warning("Failed to get group QR: %s", error)
        await callback.answer(
            "Не удалось получить QR-код, попробуйте позже.", show_alert=True
        )
        return

    if qr_png is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    await callback.message.answer_photo(
        BufferedInputFile(qr_png, filename="invite-qr.png"),
        caption=format_group_qr_caption(status, bot_username),
        parse_mode="HTML",
    )
    await callback.answer()
