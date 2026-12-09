"""Экран состава группы `group.members` в VK (Шаг 29.3).

Состав доступен любому участнику: имена, роли и право добавлять ДЗ. Менять
права здесь нельзя — это делает владелец в `group.settings`. VK показывает
по 6 участников на страницу, чтобы уложиться в лимит 10 кнопок / 6 рядов.
Старые callback `members:perm`/`members:policy` остаются рабочими.
"""

from __future__ import annotations

import logging

import httpx

from bot import api_client
from bot.api_client import ApiError
from vk_bot import formatting
from vk_bot.keyboards import members_keyboard, onboarding_keyboard

logger = logging.getLogger("miracle.vk_bot.members")

NOT_IN_GROUP_TEXT = "Вы не в группе. Создайте её или присоединитесь по коду."
OWNER_ONLY_TEXT = "Доступно только владельцу группы."
POLICY_CHANGED_TEXT = "Политика обновлена"
PERMISSION_CHANGED_TEXT = "Право обновлено"


def _error_text(error: Exception) -> str:
    if isinstance(error, ApiError):
        return (
            formatting.SERVICE_UNAVAILABLE_TEXT
            if error.status_code >= 500
            else formatting.GENERIC_ERROR_TEXT
        )
    return formatting.SERVICE_UNAVAILABLE_TEXT


async def _load_members(
    user_id: int, page: int = 0
) -> tuple[str, dict, int, int] | None:
    """Текст, клавиатура, страница и число страниц; None — нет группы."""
    status = await api_client.get_my_group(user_id, platform="vk")
    if status is None:
        return None
    members = await api_client.list_members(user_id, platform="vk")
    if members is None:
        return None
    text, page, pages = formatting.format_members_screen(members, page=page)
    return text, members_keyboard(page, pages), page, pages


async def handle_members(bot, message) -> None:
    """`/members` — алиас `group.members`."""
    try:
        rendered = await _load_members(message.user_id)
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("VK /members failed: %s", error)
        await bot.send_main_menu(message.peer_id, _error_text(error))
        return

    if rendered is None:
        await bot.send(
            message.peer_id,
            NOT_IN_GROUP_TEXT,
            keyboard=onboarding_keyboard(),
        )
        return

    text, keyboard, _, _ = rendered
    await bot.send(message.peer_id, text, keyboard=keyboard)


async def handle_members_callback(bot, callback) -> dict | None:
    """Открыть состав из карточки группы."""
    try:
        page = int(callback.payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    try:
        rendered = await _load_members(callback.user_id, page=page)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}

    if rendered is None:
        return {"type": "show_snackbar", "text": NOT_IN_GROUP_TEXT}

    text, keyboard, _, _ = rendered
    await bot.edit(callback, text, keyboard)
    return None


async def _refresh(
    bot, callback, toast: str, page: int = 0
) -> dict | None:
    try:
        rendered = await _load_members(callback.user_id, page=page)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}

    if rendered is None:
        return {"type": "show_snackbar", "text": NOT_IN_GROUP_TEXT}

    text, keyboard, _, _ = rendered
    await bot.edit(callback, text, keyboard)
    return {"type": "show_snackbar", "text": toast}


async def _notify_member(bot, user_id: int) -> None:
    """Сообщить участнику о выданном праве; сбой отправки не критичен."""
    try:
        await bot.send(user_id, formatting.PERMISSION_GRANTED_TEXT)
    except Exception as error:  # noqa: BLE001 — VK API/сеть
        logger.info("Cannot notify VK user %s: %s", user_id, error)


async def handle_members_permission(bot, callback) -> dict | None:
    payload = callback.payload
    target_platform = "vk" if payload.get("platform") == "vk" else "telegram"
    target_id = payload.get("user_id")
    can_post = bool(payload.get("can_post"))
    if target_id is None:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}

    try:
        await api_client.set_member_permission(
            callback.user_id,
            int(target_id),
            can_post,
            platform="vk",
            target_platform=target_platform,
        )
    except ApiError as error:
        if error.status_code == 403:
            return {"type": "show_snackbar", "text": OWNER_ONLY_TEXT}
        logger.warning("VK /members permission failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK /members permission: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }

    if can_post and target_platform == "vk":
        await _notify_member(bot, int(target_id))

    return await _refresh(bot, callback, PERMISSION_CHANGED_TEXT)


async def handle_members_policy(bot, callback) -> dict | None:
    policy = str(callback.payload.get("policy") or "").strip()
    if policy not in ("everyone", "owner_only"):
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}

    try:
        await api_client.set_policy(callback.user_id, policy, platform="vk")
    except ApiError as error:
        if error.status_code == 403:
            return {"type": "show_snackbar", "text": OWNER_ONLY_TEXT}
        logger.warning("VK /members policy failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK /members policy: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }

    return await _refresh(bot, callback, POLICY_CHANGED_TEXT)


__all__ = [
    "handle_members",
    "handle_members_callback",
    "handle_members_permission",
    "handle_members_policy",
]
