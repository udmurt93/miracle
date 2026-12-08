"""Старт, помощь, отмена и онбординг VK-бота."""

from __future__ import annotations

import logging

from bot import api_client
from bot.api_client import ApiError
from vk_bot import formatting
from vk_bot.keyboards import (
    cancel_keyboard,
    empty_inline_keyboard,
    group_screen_keyboard,
    onboarding_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.start")

STATE_GROUP_NAME = "waiting_for_group_name"
STATE_INVITE_CODE = "waiting_for_code"


async def _show_group(bot, peer_id: int, user_id: int, status: dict) -> None:
    """Карточка группы + нижнее меню (отдельным сообщением)."""
    try:
        members = await api_client.list_members(user_id, platform="vk")
    except Exception as error:  # noqa: BLE001 — карточку покажем без состава
        logger.warning("Cannot load VK group members: %s", error)
        members = []
    text = formatting.format_group_card(status, members or [], bot.vk_app_id)
    await bot.send(
        peer_id,
        text,
        keyboard=group_screen_keyboard(bool(status.get("is_owner"))),
    )
    await bot.send_main_menu(peer_id, formatting.MENU_HINT_TEXT)


async def _show_onboarding(bot, peer_id: int) -> None:
    await bot.send(
        peer_id,
        formatting.ONBOARDING_TEXT,
        keyboard=onboarding_keyboard(),
    )
    await bot.send_main_menu(peer_id, formatting.MENU_HINT_TEXT)


async def show_current_group_or_onboarding(bot, peer_id: int, user_id: int) -> None:
    status = await api_client.get_my_group(user_id, platform="vk")
    if status is None:
        await _show_onboarding(bot, peer_id)
    else:
        await _show_group(bot, peer_id, user_id, status)


async def handle_start(bot, message) -> None:
    """`/start`, «Начать» и payload `{"command": "start"}`."""
    bot.fsm.clear(message.user_id)
    await bot.profiles.register(message.user_id)
    await show_current_group_or_onboarding(bot, message.peer_id, message.user_id)


async def handle_help(bot, message) -> None:
    await bot.send_main_menu(message.peer_id, formatting.HELP_TEXT)


async def handle_cancel(bot, message) -> None:
    bot.fsm.clear(message.user_id)
    await bot.send_main_menu(message.peer_id, formatting.CANCELLED_TEXT)


async def handle_cancel_callback(bot, callback) -> dict | None:
    bot.fsm.clear(callback.user_id)
    await bot.edit(callback, formatting.CANCELLED_TEXT, empty_inline_keyboard())
    await bot.send_main_menu(callback.peer_id, formatting.MENU_HINT_TEXT)
    return None


async def handle_onboarding_create(bot, callback) -> dict | None:
    bot.fsm.set_state(callback.user_id, STATE_GROUP_NAME)
    await bot.edit(callback, formatting.GROUP_NAME_PROMPT, cancel_keyboard())
    return None


async def handle_onboarding_join(bot, callback) -> dict | None:
    bot.fsm.set_state(callback.user_id, STATE_INVITE_CODE)
    await bot.edit(callback, formatting.INVITE_CODE_PROMPT, cancel_keyboard())
    return None


async def handle_group_name(bot, message) -> None:
    """FSM: пользователь прислал название новой группы."""
    name = (message.text or "").strip()
    if not name:
        await bot.send(
            message.peer_id,
            formatting.GROUP_NAME_PROMPT,
            keyboard=cancel_keyboard(),
        )
        return
    try:
        status = await api_client.create_group(
            message.user_id,
            full_name=await bot.profiles.full_name(message.user_id),
            name=name,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code == 409:
            bot.fsm.clear(message.user_id)
            await show_current_group_or_onboarding(
                bot, message.peer_id, message.user_id
            )
            return
        logger.warning("VK create_group failed: %s", error)
        await bot.send_main_menu(
            message.peer_id,
            formatting.SERVICE_UNAVAILABLE_TEXT
            if error.status_code >= 500
            else formatting.GENERIC_ERROR_TEXT,
        )
        return

    bot.fsm.clear(message.user_id)
    await bot.profiles.sync(message.user_id)
    await _show_group(bot, message.peer_id, message.user_id, status)


async def handle_invite_code(bot, message) -> None:
    """FSM: пользователь прислал код приглашения."""
    code = (message.text or "").strip().upper()
    if not code:
        await bot.send(
            message.peer_id,
            formatting.INVITE_CODE_PROMPT,
            keyboard=cancel_keyboard(),
        )
        return
    await _join_by_code(bot, message.peer_id, message.user_id, code)


async def _join_by_code(bot, peer_id: int, user_id: int, code: str) -> None:
    try:
        status = await api_client.join_group(
            user_id,
            full_name=await bot.profiles.full_name(user_id),
            invite_code=code,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code == 404:
            # Состояние не сбрасываем: можно повторить ввод.
            await bot.send(
                peer_id,
                "Код не найден. Попробуйте ещё раз или отправьте /cancel.",
            )
            return
        logger.warning("VK join_group failed: %s", error)
        await bot.send_main_menu(
            peer_id,
            formatting.SERVICE_UNAVAILABLE_TEXT
            if error.status_code >= 500
            else formatting.GENERIC_ERROR_TEXT,
        )
        return

    bot.fsm.clear(user_id)
    # Профиля могло не быть до вступления: PATCH /users/me сработает только
    # теперь, когда бэкенд создал пользователя из join.
    await bot.profiles.sync(user_id)
    await _show_group(bot, peer_id, user_id, status)


async def handle_join_command(bot, message, raw_args: str) -> None:
    code = (raw_args or "").strip().upper()
    if not code:
        bot.fsm.set_state(message.user_id, STATE_INVITE_CODE)
        await bot.send(
            message.peer_id,
            formatting.INVITE_CODE_PROMPT,
            keyboard=cancel_keyboard(),
        )
        return
    await _join_by_code(bot, message.peer_id, message.user_id, code)


__all__ = [
    "STATE_GROUP_NAME",
    "STATE_INVITE_CODE",
    "handle_cancel",
    "handle_cancel_callback",
    "handle_group_name",
    "handle_help",
    "handle_invite_code",
    "handle_join_command",
    "handle_onboarding_create",
    "handle_onboarding_join",
    "handle_start",
    "show_current_group_or_onboarding",
]
