"""Экран состава группы `group.members` в VK (Шаг 29.3).

Состав доступен любому участнику: имена, роли и право вести ДЗ группы.
Владелец здесь же выдаёт/забирает это право и удаляет участников; передача
владения и остальные настройки — в `group.settings`. Старые callback
`members:perm`/`members:policy` остаются рабочими.
"""

from __future__ import annotations

import logging

import httpx

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import NOT_IN_GROUP_TEXT, OWNER_ONLY_TEXT
from vk_bot import formatting
from vk_bot.keyboards import (
    member_kick_keyboard,
    members_keyboard,
    onboarding_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.members")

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
    is_owner = bool(status.get("is_owner"))
    text, page, pages = formatting.format_members_screen(
        members, page=page, is_owner=is_owner
    )
    return (
        text,
        members_keyboard(members, page, pages, is_owner=is_owner),
        page,
        pages,
    )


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

    return await _refresh(
        bot,
        callback,
        (
            "Право вести ДЗ группы выдано"
            if can_post
            else "Право вести ДЗ группы забрано"
        ),
    )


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


async def handle_members_kick(bot, callback) -> dict | None:
    """Спросить подтверждение удаления участника."""
    payload = callback.payload
    target_platform = "vk" if payload.get("platform") == "vk" else "telegram"
    target_id = payload.get("user_id")
    try:
        page = int(payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    if target_id is None:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}

    try:
        members = await api_client.list_members(callback.user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}

    member = next(
        (
            item
            for item in members or []
            if (
                item.get("vk_user_id")
                if target_platform == "vk"
                else item.get("telegram_user_id")
            )
            == int(target_id)
        ),
        None,
    )
    if member is None:
        return {"type": "show_snackbar", "text": "Участник не найден"}

    text = (
        f"Удалить участника {formatting.member_name(member)} из группы?\n\n"
        "Его личные задания будут удалены, групповые останутся. "
        "Вернуться можно по коду приглашения."
    )
    await bot.edit(
        callback,
        text,
        member_kick_keyboard(target_platform, int(target_id), page),
    )
    return None


async def handle_members_kick_confirm(bot, callback) -> dict | None:
    """Подтверждённое удаление участника: запрос к бэкенду и перерисовка."""
    payload = callback.payload
    target_platform = "vk" if payload.get("platform") == "vk" else "telegram"
    target_id = payload.get("user_id")
    try:
        page = int(payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    if target_id is None:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}

    try:
        await api_client.remove_member(
            callback.user_id,
            int(target_id),
            platform="vk",
            target_platform=target_platform,
        )
    except ApiError as error:
        if error.status_code == 403:
            return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
        logger.warning("VK remove_member failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK remove_member: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }

    return await _refresh(bot, callback, "Участник удалён", page=page)


__all__ = [
    "handle_members",
    "handle_members_callback",
    "handle_members_permission",
    "handle_members_policy",
    "handle_members_kick",
    "handle_members_kick_confirm",
]
