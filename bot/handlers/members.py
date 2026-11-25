"""Управление группой: состав участников и политика публикации.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.
Команда `/members` доступна только владельцу: бэкенд отвечает 403 остальным,
и бот показывает это понятным текстом. Кнопки под сообщением меняют право
публикации конкретного участника и политику для новых участников.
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
NOT_IN_GROUP_TEXT = "Вы ещё не в группе."
OWNER_ONLY_TEXT = "Эта команда только для владельца группы."
PERMISSION_GRANTED_TEXT = "Владелец разрешил вам добавлять задания"


async def _render_members(
    telegram_user_id: int,
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать сообщение со списком участников.

    None, если пользователя нет в группе. ApiError (в том числе 403 «не
    владелец») и сетевые ошибки пробрасываются наружу — их разбирает хендлер.
    """
    status = await api_client.get_my_group(telegram_user_id)
    if status is None:
        return None

    # Бэкенд с Шага 19 отдаёт состав любому участнику (это нужно объединённому
    # экрану «👥 Группа»), но `/members` остаётся экраном УПРАВЛЕНИЯ правами:
    # участнику кнопки `perm:`/`policy:` недоступны, поэтому ему — тот же 403,
    # что и раньше. Состав он видит в разделе «Группа».
    if not status.get("is_owner"):
        raise ApiError(403, "Only the group owner can do this")

    members = await api_client.list_members(telegram_user_id)
    if members is None:
        return None

    return format_members(members, status["posting_policy"])


async def _notify_member(callback: CallbackQuery, telegram_user_id: int) -> None:
    """Сообщить участнику о выданном праве публикации.

    Ошибки отправки не критичны: участник мог ни разу не открыть бота, и
    тогда Telegram запрещает писать ему первым. Поток владельца не ломаем.
    """
    try:
        await callback.bot.send_message(telegram_user_id, PERMISSION_GRANTED_TEXT)
    except TelegramAPIError as error:
        logger.info("Cannot notify user %s: %s", telegram_user_id, error)


async def _edit_members_message(callback: CallbackQuery) -> None:
    """Перерисовать сообщение со списком участников после изменения."""
    try:
        rendered = await _render_members(callback.from_user.id)
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer("Только для владельца", show_alert=True)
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


@router.message(Command("members"))
async def handle_members(message: Message) -> None:
    """Показать состав группы и кнопки управления правами (только владельцу)."""
    try:
        rendered = await _render_members(message.from_user.id)
    except ApiError as error:
        if error.status_code == 403:
            await message.answer(OWNER_ONLY_TEXT)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await message.answer(
            SERVICE_UNAVAILABLE_TEXT
            if error.status_code >= 500
            else GENERIC_ERROR_TEXT
        )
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


@router.callback_query(F.data.startswith("perm:"))
async def handle_permission_toggle(callback: CallbackQuery) -> None:
    """Выдать/снять право публикации участнику и перерисовать список."""
    _, raw_user_id, raw_value = callback.data.split(":")
    target_id = int(raw_user_id)
    can_post = raw_value == "1"

    try:
        await api_client.set_member_permission(
            callback.from_user.id, target_id, can_post
        )
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer("Только для владельца", show_alert=True)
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
    """Сменить политику публикации для новых участников и перерисовать список."""
    policy = callback.data.split(":", 1)[1]

    try:
        await api_client.set_policy(callback.from_user.id, policy)
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer("Только для владельца", show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось изменить политику", show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_policy: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _edit_members_message(callback)
