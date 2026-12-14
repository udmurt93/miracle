"""Экран «👥 Группа»: карточка, QR, состав, настройки и выход."""

from __future__ import annotations

import io
import logging

import httpx
import segno

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import MENU_HIDDEN_AFTER_LEAVE_TEXT, QR_ERROR_TEXT
from vk_bot import formatting
from vk_bot.keyboards import (
    empty_inline_keyboard,
    empty_keyboard,
    group_screen_keyboard,
    leave_confirmation_keyboard,
    onboarding_keyboard,
    owner_confirmation_keyboard,
    owner_selection_keyboard,
    settings_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.groups")

POLICY_CHANGED_TEXT = "Политика обновлена"
PERMISSION_CHANGED_TEXT = "Право обновлено"
MENU_HIDDEN_TEXT = MENU_HIDDEN_AFTER_LEAVE_TEXT


def _error_text(error: Exception) -> str:
    if isinstance(error, ApiError):
        return (
            formatting.SERVICE_UNAVAILABLE_TEXT
            if error.status_code >= 500
            else formatting.GENERIC_ERROR_TEXT
        )
    return formatting.SERVICE_UNAVAILABLE_TEXT


def _qr_png(data: str) -> bytes:
    """PNG QR-кода через segno (без PIL и сторонних обёрток)."""
    qr = segno.make(data)
    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=8, border=2)
    return buffer.getvalue()


async def _load_screen(bot, user_id: int) -> tuple[dict, list[dict]] | None:
    status = await api_client.get_my_group(user_id, platform="vk")
    if status is None:
        return None
    try:
        members = await api_client.list_members(user_id, platform="vk")
    except ApiError as error:
        logger.warning("Cannot load VK members: %s", error)
        members = []
    return status, members or []


async def _send_group_screen(bot, peer_id: int, user_id: int) -> bool:
    """Отправить карточку группы; False — пользователь не в группе."""
    try:
        loaded = await _load_screen(bot, user_id)
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("Cannot load VK group screen: %s", error)
        await bot.send_main_menu(peer_id, _error_text(error))
        return False
    if loaded is None:
        await bot.send(
            peer_id,
            formatting.NOT_IN_GROUP_TEXT,
            keyboard=onboarding_keyboard(),
        )
        return False
    status, members = loaded
    text = formatting.format_group_card(status, members, bot.vk_app_id)
    await bot.send(
        peer_id,
        text,
        keyboard=group_screen_keyboard(bool(status.get("is_owner"))),
    )
    return True


async def handle_group(bot, message) -> None:
    """`/group` и кнопка «👥 Группа»."""
    await _send_group_screen(bot, message.peer_id, message.user_id)


async def handle_group_back(bot, callback) -> dict | None:
    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    await bot.edit(
        callback,
        formatting.format_group_card(status, members, bot.vk_app_id),
        group_screen_keyboard(bool(status.get("is_owner"))),
    )
    return None


async def handle_group_settings(bot, callback) -> dict | None:
    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    if not status.get("is_owner"):
        return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
    try:
        page = int(callback.payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    text, page, _ = formatting.format_group_settings(
        members, status.get("posting_policy", ""), page=page
    )
    await bot.edit(
        callback,
        text,
        settings_keyboard(members, status.get("posting_policy", ""), page),
    )
    return None


async def _refresh_settings(
    bot, callback, toast: str, page: int = 0
) -> dict | None:
    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    if not status.get("is_owner"):
        return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
    text, page, _ = formatting.format_group_settings(
        members, status.get("posting_policy", ""), page=page
    )
    await bot.edit(
        callback,
        text,
        settings_keyboard(members, status.get("posting_policy", ""), page),
    )
    return {"type": "show_snackbar", "text": toast}


async def handle_settings_policy(bot, callback) -> dict | None:
    policy = str(callback.payload.get("policy") or "").strip()
    if policy not in ("everyone", "owner_only"):
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}
    try:
        await api_client.set_policy(
            callback.user_id,
            policy,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code == 403:
            return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
        logger.warning("VK set_policy failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK set_policy: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }
    return await _refresh_settings(
        bot,
        callback,
        (
            "Права выданы всем участникам"
            if policy == "everyone"
            else "Права забраны у всех участников"
        ),
        page=0,
    )


async def handle_settings_permission(bot, callback) -> dict | None:
    payload = callback.payload
    target_platform = "vk" if payload.get("platform") == "vk" else "telegram"
    target_id = payload.get("user_id")
    can_post = bool(payload.get("can_post"))
    if target_id is None:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}
    try:
        page = int(payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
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
            return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
        logger.warning("VK set_member_permission failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK permission: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }

    if can_post and target_platform == "vk":
        # TG уведомляет участника; VK может написать только VK-участнику.
        try:
            await bot.send(int(target_id), formatting.PERMISSION_GRANTED_TEXT)
        except Exception as error:  # noqa: BLE001 — уведомление не критично
            logger.info("Cannot notify VK user %s: %s", target_id, error)

    return await _refresh_settings(
        bot, callback, PERMISSION_CHANGED_TEXT, page=page
    )


def _find_member(
    members: list[dict], platform: str, user_id: int
) -> dict | None:
    key = "vk_user_id" if platform == "vk" else "telegram_user_id"
    return next(
        (member for member in members if member.get(key) == user_id),
        None,
    )


async def handle_settings_owner(bot, callback) -> dict | None:
    """Показать список участников для передачи владения."""
    try:
        page = int(callback.payload.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    if not status.get("is_owner"):
        return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
    text, page, _ = formatting.format_owner_selection(members, page=page)
    await bot.edit(callback, text, owner_selection_keyboard(members, page))
    return None


async def handle_settings_owner_pick(bot, callback) -> dict | None:
    """Подтверждение передачи владения выбранному участнику."""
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
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    if not status.get("is_owner"):
        return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
    member = _find_member(members, target_platform, int(target_id))
    if member is None:
        return {"type": "show_snackbar", "text": "Участник не найден"}
    await bot.edit(
        callback,
        formatting.format_owner_confirmation(member),
        owner_confirmation_keyboard(member, page),
    )
    return None


async def handle_settings_owner_confirm(bot, callback) -> dict | None:
    """Передать владение и показать старом владельцу карточку как участнику."""
    payload = callback.payload
    target_platform = "vk" if payload.get("platform") == "vk" else "telegram"
    target_id = payload.get("user_id")
    if target_id is None:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}
    try:
        await api_client.transfer_owner(
            callback.user_id,
            int(target_id),
            platform="vk",
            target_platform=target_platform,
        )
    except ApiError as error:
        if error.status_code == 403:
            return {"type": "show_snackbar", "text": formatting.NOT_OWNER_TEXT}
        logger.warning("VK transfer_owner failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("Backend unavailable on VK transfer_owner: %s", error)
        return {
            "type": "show_snackbar",
            "text": formatting.SERVICE_UNAVAILABLE_TEXT,
        }

    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    status, members = loaded
    await bot.edit(
        callback,
        formatting.format_group_card(status, members, bot.vk_app_id),
        group_screen_keyboard(False),
    )
    return {"type": "show_snackbar", "text": "Владение передано"}


async def handle_group_leave_prompt(bot, callback) -> dict | None:
    try:
        status = await api_client.get_my_group(callback.user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if status is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}
    await bot.send(
        callback.peer_id,
        formatting.format_leave_confirmation(status),
        keyboard=leave_confirmation_keyboard(),
    )
    return None


async def handle_leave_command(bot, message) -> None:
    try:
        status = await api_client.get_my_group(message.user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        await bot.send_main_menu(message.peer_id, _error_text(error))
        return
    if status is None:
        await bot.send_main_menu(message.peer_id, formatting.NOT_IN_GROUP_TEXT)
        return
    await bot.send(
        message.peer_id,
        formatting.format_leave_confirmation(status),
        keyboard=leave_confirmation_keyboard(),
    )


async def handle_leave_confirm(bot, callback) -> dict | None:
    try:
        left = await api_client.leave_group(callback.user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if not left:
        await bot.edit(
            callback, formatting.NOT_IN_GROUP_TEXT, empty_inline_keyboard()
        )
        return None
    await bot.edit(
        callback,
        formatting.ONBOARDING_TEXT,
        onboarding_keyboard(),
    )
    # Меню скрываем: кнопки разделов без группы ведут в пустоту до /start.
    await bot.send(
        callback.peer_id, MENU_HIDDEN_TEXT, keyboard=empty_keyboard()
    )
    return None


async def handle_leave_cancel(bot, callback) -> dict | None:
    """«Отмена» возвращает на исходный экран: карточку или настройки."""
    try:
        loaded = await _load_screen(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if loaded is None:
        await bot.edit(
            callback,
            formatting.ONBOARDING_TEXT,
            onboarding_keyboard(),
        )
        return None
    status, members = loaded
    if status.get("is_owner"):
        text, page, _ = formatting.format_group_settings(
            members, status.get("posting_policy", "")
        )
        await bot.edit(
            callback,
            text,
            settings_keyboard(
                members, status.get("posting_policy", ""), page
            ),
        )
    else:
        await bot.edit(
            callback,
            formatting.format_group_card(status, members, bot.vk_app_id),
            group_screen_keyboard(bool(status.get("is_owner"))),
        )
    return None


async def handle_group_qr(bot, callback) -> dict | None:
    try:
        status = await api_client.get_my_group(callback.user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}
    if status is None:
        return {"type": "show_snackbar", "text": formatting.NOT_IN_GROUP_TEXT}

    link = formatting.invite_link(status, bot.vk_app_id)
    data = link or str(status.get("invite_code") or "")
    if not data:
        return {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}

    try:
        png = _qr_png(data)
        attachment = await bot.api.upload_photo(
            png,
            peer_id=callback.peer_id,
            filename="invite-qr.png",
            content_type="image/png",
        )
    except Exception as error:  # noqa: BLE001 — VK/сеть, покажем понятный текст
        logger.warning("Cannot send VK QR: %s", error)
        return {
            "type": "show_snackbar",
            "text": QR_ERROR_TEXT,
        }

    await bot.send(
        callback.peer_id,
        formatting.format_qr_caption(status, bot.vk_app_id),
        attachment=attachment,
    )
    return None


__all__ = [
    "handle_group",
    "handle_group_back",
    "handle_group_leave_prompt",
    "handle_group_qr",
    "handle_group_settings",
    "handle_leave_cancel",
    "handle_leave_command",
    "handle_leave_confirm",
    "handle_settings_permission",
    "handle_settings_policy",
    "handle_settings_owner",
    "handle_settings_owner_confirm",
    "handle_settings_owner_pick",
]
