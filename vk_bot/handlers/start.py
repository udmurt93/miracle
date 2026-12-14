"""Старт, помощь, отмена и онбординг VK-бота.

Шаг 29.8: тексты онбординга и ошибок берутся из `bot_shared.texts`, чтобы
TG и VK не расходились. Старые callback'и (`onboarding:create`,
`onboarding:join`, `cancel`) остаются рабочими алиасами.
"""

from __future__ import annotations

import logging

import httpx

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import (
    INVALID_INVITE_CODE_TEXT,
    MENU_HINT_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT,
    ONBOARDING_CREATE_CONFIRM_TEXT,
    ONBOARDING_JOIN_PROMPT_TEXT,
    ONBOARDING_START_TEXT,
    SERVICE_UNAVAILABLE_TEXT,
    api_error_text,
)
from vk_bot import formatting
from vk_bot.keyboards import (
    empty_inline_keyboard,
    onboarding_create_keyboard,
    onboarding_join_keyboard,
    onboarding_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.start")

STATE_INVITE_CODE = "waiting_for_code"

# Префикс ref приглашения: https://vk.com/write-<id>?ref=join_<code>.
JOIN_PREFIX = "join_"


def _error_text(error: Exception) -> str:
    if isinstance(error, ApiError):
        return api_error_text(error.status_code)
    return SERVICE_UNAVAILABLE_TEXT


def _group_status_text(status: dict, bot, prefix: str = "") -> str:
    return prefix + formatting.format_group_status(status, bot.group_id)


async def _show_group(bot, peer_id: int, status: dict) -> None:
    """Статус группы + нижнее меню — как `/start` в TG, без состава."""
    await bot.send(peer_id, _group_status_text(status, bot))
    await bot.send_main_menu(peer_id, MENU_HINT_TEXT)


async def _edit_group_status(bot, callback, status: dict, prefix: str = "") -> None:
    await bot.edit(
        callback,
        _group_status_text(status, bot, prefix),
        empty_inline_keyboard(),
    )
    await bot.send_main_menu(callback.peer_id, MENU_HINT_TEXT)


async def _show_onboarding(bot, peer_id: int) -> None:
    # Меню разделов без группы не показываем: работают только онбординг-кнопки.
    await bot.send(
        peer_id,
        ONBOARDING_START_TEXT,
        keyboard=onboarding_keyboard(),
    )


async def _edit_onboarding(bot, callback) -> None:
    await bot.edit(
        callback,
        ONBOARDING_START_TEXT,
        onboarding_keyboard(),
    )


async def show_current_group_or_onboarding(bot, peer_id: int, user_id: int) -> None:
    try:
        status = await api_client.get_my_group(user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("VK get_my_group failed: %s", error)
        await bot.send_main_menu(peer_id, _error_text(error))
        return
    if status is None:
        await _show_onboarding(bot, peer_id)
    else:
        await _show_group(bot, peer_id, status)


async def _current_group(bot, user_id: int) -> dict | None:
    return await api_client.get_my_group(user_id, platform="vk")


async def handle_start(bot, message) -> None:
    """`/start`, «Начать» и payload `{"command": "start"}`."""
    bot.fsm.clear(message.user_id)
    await bot.profiles.register(message.user_id)
    await show_current_group_or_onboarding(bot, message.peer_id, message.user_id)


async def handle_help(bot, message) -> None:
    await bot.send_main_menu(message.peer_id, formatting.HELP_TEXT)


async def handle_cancel(bot, message) -> None:
    state = bot.fsm.get_state(message.user_id)
    bot.fsm.clear(message.user_id)
    if state == STATE_INVITE_CODE:
        await _show_onboarding(bot, message.peer_id)
        return
    await bot.send_main_menu(message.peer_id, formatting.CANCELLED_TEXT)


async def handle_cancel_callback(bot, callback) -> dict | None:
    state = bot.fsm.get_state(callback.user_id)
    bot.fsm.clear(callback.user_id)
    if state == STATE_INVITE_CODE:
        # Старый callback `cancel` из ввода кода ведёт в onboarding.start.
        await _edit_onboarding(bot, callback)
        return None
    await bot.edit(callback, formatting.CANCELLED_TEXT, empty_inline_keyboard())
    await bot.send_main_menu(callback.peer_id, MENU_HINT_TEXT)
    return None


async def handle_onboarding_create_start(bot, callback) -> dict | None:
    """Показать подтверждение создания группы (раздел 10.2)."""
    bot.fsm.clear(callback.user_id)
    try:
        status = await _current_group(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}

    if status is not None:
        await _edit_group_status(
            bot,
            callback,
            status,
            ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT + "\n\n",
        )
        return None

    await bot.edit(
        callback,
        ONBOARDING_CREATE_CONFIRM_TEXT,
        onboarding_create_keyboard(),
    )
    return None


async def handle_onboarding_create_confirm(bot, callback) -> dict | None:
    """Создать группу после подтверждения."""
    bot.fsm.clear(callback.user_id)
    try:
        status = await api_client.create_group(
            callback.user_id,
            full_name=await bot.profiles.full_name(callback.user_id),
            platform="vk",
        )
    except ApiError as error:
        if error.status_code == 409:
            try:
                current = await _current_group(bot, callback.user_id)
            except (ApiError, httpx.HTTPError) as nested:
                return {"type": "show_snackbar", "text": _error_text(nested)}
            if current is not None:
                await _edit_group_status(
                    bot,
                    callback,
                    current,
                    ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT + "\n\n",
                )
                return None
        logger.warning("VK create_group failed: %s", error)
        return {"type": "show_snackbar", "text": _error_text(error)}
    except httpx.HTTPError as error:
        logger.warning("VK create_group unavailable: %s", error)
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}

    await bot.profiles.sync(callback.user_id)
    await _edit_group_status(bot, callback, status)
    return None


async def handle_onboarding_create_cancel(bot, callback) -> dict | None:
    bot.fsm.clear(callback.user_id)
    await _edit_onboarding(bot, callback)
    return None


async def handle_onboarding_join(bot, callback) -> dict | None:
    """Запросить код; если уже в группе — карточка и пояснение."""
    try:
        status = await _current_group(bot, callback.user_id)
    except (ApiError, httpx.HTTPError) as error:
        return {"type": "show_snackbar", "text": _error_text(error)}

    if status is not None:
        await _edit_group_status(
            bot,
            callback,
            status,
            ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT + "\n\n",
        )
        return None

    bot.fsm.set_state(callback.user_id, STATE_INVITE_CODE)
    await bot.edit(
        callback,
        ONBOARDING_JOIN_PROMPT_TEXT,
        onboarding_join_keyboard(),
    )
    return None


async def handle_onboarding_join_cancel(bot, callback) -> dict | None:
    bot.fsm.clear(callback.user_id)
    await _edit_onboarding(bot, callback)
    return None


async def handle_invite_code(bot, message) -> None:
    """FSM: пользователь прислал код приглашения."""
    code = (message.text or "").strip().upper()
    if not code:
        await bot.send(
            message.peer_id,
            ONBOARDING_JOIN_PROMPT_TEXT,
            keyboard=onboarding_join_keyboard(),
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
                INVALID_INVITE_CODE_TEXT,
                keyboard=onboarding_join_keyboard(),
            )
            return
        logger.warning("VK join_group failed: %s", error)
        await bot.send(
            peer_id,
            _error_text(error),
            keyboard=onboarding_join_keyboard(),
        )
        return
    except httpx.HTTPError as error:
        logger.warning("VK join_group unavailable: %s", error)
        await bot.send(
            peer_id,
            SERVICE_UNAVAILABLE_TEXT,
            keyboard=onboarding_join_keyboard(),
        )
        return

    bot.fsm.clear(user_id)
    # Профиля могло не быть до вступления: PATCH /users/me сработает только
    # теперь, когда бэкенд создал пользователя из join.
    await bot.profiles.sync(user_id)
    await _show_group(bot, peer_id, status)


async def handle_join_command(bot, message, raw_args: str) -> None:
    try:
        current = await _current_group(bot, message.user_id)
    except (ApiError, httpx.HTTPError) as error:
        await bot.send_main_menu(message.peer_id, _error_text(error))
        return
    if current is not None:
        await bot.send(
            message.peer_id,
            ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT
            + "\n\n"
            + _group_status_text(current, bot),
        )
        await bot.send_main_menu(message.peer_id, MENU_HINT_TEXT)
        return

    code = (raw_args or "").strip().upper()
    if not code:
        bot.fsm.set_state(message.user_id, STATE_INVITE_CODE)
        await bot.send(
            message.peer_id,
            ONBOARDING_JOIN_PROMPT_TEXT,
            keyboard=onboarding_join_keyboard(),
        )
        return
    await _join_by_code(bot, message.peer_id, message.user_id, code)


def parse_ref_code(ref: str) -> str:
    """Код из `ref` ссылки приглашения: только формат `join_<code>`."""
    value = (ref or "").strip()
    if not value.casefold().startswith(JOIN_PREFIX):
        return ""
    return value[len(JOIN_PREFIX) :].strip().upper()


async def handle_invite_ref(bot, message) -> bool:
    """Вступить в группу по `ref` из ссылки `vk.com/write-...?ref=join_<code>`.

    Возвращает True, если сообщение обработано. Юзер уже в группе — False:
    сообщение (обычно `/start`) идёт по обычному пути. Ошибка бэкенда тоже
    False, чтобы `/start` показал свой понятный текст, а не молчал.
    """
    code = parse_ref_code(getattr(message, "ref", ""))
    if not code:
        return False
    try:
        current = await _current_group(bot, message.user_id)
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("VK invite ref lookup failed: %s", error)
        return False
    if current is not None:
        return False
    await _join_by_code(bot, message.peer_id, message.user_id, code)
    return True


__all__ = [
    "STATE_INVITE_CODE",
    "handle_cancel",
    "handle_cancel_callback",
    "handle_help",
    "handle_invite_code",
    "handle_invite_ref",
    "handle_join_command",
    "handle_onboarding_create_cancel",
    "handle_onboarding_create_confirm",
    "handle_onboarding_create_start",
    "handle_onboarding_join",
    "handle_onboarding_join_cancel",
    "handle_start",
    "parse_ref_code",
    "show_current_group_or_onboarding",
]
