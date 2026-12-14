"""Экран состава группы `group.members` (Шаг 29.3).

Состав доступен любому участнику: имена, роли и право вести ДЗ группы.
Владелец здесь же выдаёт/забирает это право и удаляет участников; передача
владения и остальные настройки — в `group.settings`. Старые
callback-префиксы `perm:`/`policy:` продолжают работать для сообщений,
отправленных до обновления, но перерисовывают уже информационный экран.
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import format_member_name, format_members
from bot.keyboards import onboarding_keyboard
from bot_shared.texts import (
    GENERIC_ERROR_TEXT,
    NOT_IN_GROUP_TEXT,
    OWNER_ONLY_TEXT,
    SERVICE_UNAVAILABLE_TEXT,
    api_error_text,
)

logger = logging.getLogger("miracle.bot.members")

router = Router(name="members")

PERMISSION_GRANTED_TEXT = "Владелец разрешил вам вести ДЗ группы"


def _error_text(error: ApiError) -> str:
    return api_error_text(error.status_code)


async def _render_members(
    telegram_user_id: int, page: int = 0
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать экран состава; None — пользователя нет в группе."""
    status = await api_client.get_my_group(telegram_user_id)
    if status is None:
        return None
    members = await api_client.list_members(telegram_user_id)
    if members is None:
        return None
    return format_members(
        members,
        is_owner=bool(status.get("is_owner")),
        page=page,
    )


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


@router.callback_query(F.data.startswith("grp:members"))
async def handle_members_callback(callback: CallbackQuery) -> None:
    """Открыть состав из карточки группы (с пагинацией)."""
    parts = callback.data.split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    try:
        rendered = await _render_members(callback.from_user.id, page=page)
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


async def _edit_members_message(
    callback: CallbackQuery, page: int = 0, toast: str | None = None
) -> None:
    """Перерисовать сообщение состава после действия."""
    try:
        rendered = await _render_members(callback.from_user.id, page=page)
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
    await callback.answer(toast)


def _platform_from_code(code: str) -> str:
    return "telegram" if code == "t" else "vk"


async def _find_member(
    requester_id: int, platform_code: str, target_id: int
) -> dict | None:
    members = await api_client.list_members(requester_id)
    for member in members or []:
        member_id = (
            member.get("telegram_user_id")
            if platform_code == "t"
            else member.get("vk_user_id")
        )
        if member_id == target_id:
            return member
    return None


@router.callback_query(F.data.startswith("mperm:"))
async def handle_member_permission(callback: CallbackQuery) -> None:
    """Выдать/забрать право вести групповые ДЗ прямо на экране участников."""
    parts = callback.data.split(":")
    if len(parts) < 5:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, platform_code, raw_user_id, raw_value, raw_page = parts[:5]
    target_id = int(raw_user_id)
    target_platform = _platform_from_code(platform_code)
    can_post = raw_value == "1"
    page = int(raw_page) if raw_page.isdigit() else 0

    try:
        await api_client.set_member_permission(
            callback.from_user.id,
            target_id,
            can_post,
            target_platform=target_platform,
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

    if can_post and target_platform == "telegram":
        await _notify_member(callback, target_id)

    await _edit_members_message(
        callback,
        page=page,
        toast=(
            "Право вести ДЗ группы выдано"
            if can_post
            else "Право вести ДЗ группы забрано"
        ),
    )


@router.callback_query(F.data.startswith("mkick:"))
async def handle_member_kick(callback: CallbackQuery) -> None:
    """Удаление участника: подтверждение, затем повторный запрос к бэкенду."""
    parts = callback.data.split(":")
    if len(parts) < 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    if parts[1] == "n":
        page = int(parts[2]) if parts[2].isdigit() else 0
        await _edit_members_message(callback, page=page)
        return

    if parts[1] == "y":
        if len(parts) < 5:
            await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
            return
        platform_code, raw_user_id = parts[2], parts[3]
        page = int(parts[4]) if parts[4].isdigit() else 0
        try:
            await api_client.remove_member(
                callback.from_user.id,
                int(raw_user_id),
                target_platform=_platform_from_code(platform_code),
            )
        except ApiError as error:
            if error.status_code == 403:
                await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
                return
            logger.warning("Backend returned %s: %s", error.status_code, error.detail)
            await callback.answer("Не удалось удалить участника", show_alert=True)
            return
        except (httpx.ConnectError, httpx.TimeoutException) as error:
            logger.warning("Backend unavailable on remove_member: %s", error)
            await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
            return
        await _edit_members_message(callback, page=page, toast="Участник удалён")
        return

    platform_code, raw_user_id = parts[1], parts[2]
    page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    try:
        member = await _find_member(
            callback.from_user.id, platform_code, int(raw_user_id)
        )
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("Cannot load member for kick: %s", error)
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if member is None:
        await callback.answer("Участник не найден", show_alert=True)
        return

    name = format_member_name(member, escape_html=True)
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Удалить",
                    callback_data=(
                        f"mkick:y:{platform_code}:{raw_user_id}:{page}"
                    ),
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data=f"mkick:n:{page}",
                ),
            ]
        ]
    )
    await callback.message.edit_text(
        f"Удалить участника {name} из группы?\n\n"
        "Его личные задания будут удалены, групповые останутся. "
        "Вернуться можно по коду приглашения.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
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
