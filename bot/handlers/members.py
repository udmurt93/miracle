"""Экран состава группы `group.members` (Шаг 29.3).

Состав доступен любому участнику: имена, роли и право добавлять ДЗ. Менять
права здесь нельзя — это делает владелец в `group.settings`. Старые
callback-префиксы `perm:`/`policy:` продолжают работать для сообщений,
отправленных до обновления, но перерисовывают уже информационный экран.
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import format_members
from bot.keyboards import onboarding_keyboard

logger = logging.getLogger("miracle.bot.members")

router = Router(name="members")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
NOT_IN_GROUP_TEXT = "Вы не в группе. Создайте её или присоединитесь по коду."
OWNER_ONLY_TEXT = "Доступно только владельцу группы."
PERMISSION_GRANTED_TEXT = "Владелец разрешил вам добавлять задания"


def _error_text(error: ApiError) -> str:
    return SERVICE_UNAVAILABLE_TEXT if error.status_code >= 500 else GENERIC_ERROR_TEXT


async def _render_members(
    telegram_user_id: int,
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать информационный экран состава; None — пользователя нет в группе."""
    status = await api_client.get_my_group(telegram_user_id)
    if status is None:
        return None
    members = await api_client.list_members(telegram_user_id)
    if members is None:
        return None
    return format_members(members)


async def _notify_member(callback: CallbackQuery, telegram_user_id: int) -> None:
    """Сообщить участнику о выданном праве публикации.

    Ошибки отправки не критичны: участник мог ни разу не открыть бота, и
    тогда Telegram запрещает писать ему первым. Поток владельца не ломаем.
    """
    try:
        await callback.bot.send_message(telegram_user_id, PERMISSION_GRANTED_TEXT)
    except TelegramAPIError as error:
        logger.info("Cannot notify user %s: %s", telegram_user_id, error)


@router.message(Command("members"))
async def handle_members(message: Message) -> None:
    """Показать состав группы (алиас `group.members`)."""
    try:
        rendered = await _render_members(message.from_user.id)
    except ApiError as error:
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on /members: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if rendered is None:
        await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        return

    text, keyboard = rendered
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data == "grp:members")
async def handle_members_callback(callback: CallbackQuery) -> None:
    """Открыть состав из карточки группы."""
    try:
        rendered = await _render_members(callback.from_user.id)
    except ApiError as error:
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on grp:members: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if rendered is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    text, keyboard = rendered
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error):
            raise
    await callback.answer()


async def _edit_members_message(callback: CallbackQuery) -> None:
    """Перерисовать сообщение состава после устаревшего действия."""
    try:
        rendered = await _render_members(callback.from_user.id)
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on members refresh: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if rendered is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    text, keyboard = rendered
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise
    await callback.answer()


@router.callback_query(F.data.startswith("perm:"))
async def handle_permission_toggle(callback: CallbackQuery) -> None:
    """Устаревшая кнопка права: изменить право и перерисовать состав."""
    _, raw_user_id, raw_value = callback.data.split(":")
    target_id = int(raw_user_id)
    can_post = raw_value == "1"

    try:
        await api_client.set_member_permission(
            callback.from_user.id, target_id, can_post
        )
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось изменить право", show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_member_permission: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if can_post:
        await _notify_member(callback, target_id)

    await _edit_members_message(callback)


@router.callback_query(F.data.startswith("policy:"))
async def handle_policy_change(callback: CallbackQuery) -> None:
    """Устаревшая кнопка политики: сменить политику и перерисовать состав."""
    policy = callback.data.split(":", 1)[1]

    try:
        await api_client.set_policy(callback.from_user.id, policy)
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось изменить политику", show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_policy: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _edit_members_message(callback)
