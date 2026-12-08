"""Раздел «Уведомления» VK-бота (Шаг 27.4).

Настройки напоминаний о дедлайнах: включение, список дней «за сколько»,
время отправки, показ просроченных и часовой пояс. Значения совпадают с
Telegram-ботом и Mini App — это один и тот же контракт бэкенда.

Клавиатура укладывается в лимит VK (10 кнопок, 6 рядов), поэтому часовые
пояса разбиты на страницы.
"""

from __future__ import annotations

import logging
import re

import httpx

from bot import api_client
from bot.api_client import ApiError
from vk_bot import formatting
from vk_bot.keyboards import (
    NOTIF_DAYS_BEFORE,
    notification_settings_keyboard,
    notification_time_cancel_keyboard,
    notification_time_keyboard,
    notification_timezone_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.notifications")

STATE_TIME_INPUT = "notif_time_input"
NOTIFICATION_STATES = frozenset({STATE_TIME_INPUT})

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
NOT_IN_GROUP_TEXT = "Вы не в группе."
NO_GROUP_HINT = (
    "Настройки уведомлений доступны участникам группы. Создайте группу или "
    "войдите по коду приглашения."
)
TIME_PROMPT = (
    "⏰ Пришлите время в формате ЧЧ:ММ (например, 19:00).\n"
    "Часы и минуты — через двоеточие."
)
TIME_INVALID_TEXT = "Не понял время. Нужен формат ЧЧ:ММ, например 19:00."

_TIME_PATTERN = re.compile(r"^(?P<hour>[01]?\d|2[0-3]):(?P<minute>[0-5]?\d)$")


def _is_callback(event) -> bool:
    return hasattr(event, "event_id")


def _user_id(event) -> int:
    return int(event.user_id)


def _peer_id(event) -> int:
    return int(event.peer_id)


async def _show(bot, event, text: str, keyboard: dict | None = None) -> None:
    if _is_callback(event):
        await bot.edit(event, text, keyboard)
    elif keyboard is not None:
        await bot.send(_peer_id(event), text, keyboard=keyboard)
    else:
        await bot.send(_peer_id(event), text)


def _log_error(error: Exception, context: str) -> None:
    if isinstance(error, ApiError):
        logger.warning(
            "Backend returned %s on %s: %s", error.status_code, context, error.detail
        )
    else:
        logger.warning("Backend unavailable on %s: %s", context, error)


def _api_error_text(error: ApiError) -> str:
    if error.status_code == 404:
        return NOT_IN_GROUP_TEXT
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def parse_time_input(text: str) -> str | None:
    """Проверить и нормализовать «ЧЧ:ММ»; None — формат неверный."""
    match = _TIME_PATTERN.match((text or "").strip())
    if match is None:
        return None
    return f"{int(match.group('hour')):02d}:{int(match.group('minute')):02d}"


async def _load_settings(user_id: int) -> dict | None:
    try:
        return await api_client.get_notification_settings(user_id, platform="vk")
    except ApiError as error:
        logger.warning("Cannot load VK notification settings: %s", error)
        return None
    except httpx.HTTPError as error:
        logger.warning("Cannot load VK notification settings: %s", error)
        return None


async def _show_settings(bot, event, settings: dict) -> None:
    await _show(
        bot,
        event,
        formatting.format_notification_settings(settings),
        notification_settings_keyboard(settings),
    )


async def handle_notifications(bot, message) -> None:
    """Открыть экран настроек уведомлений."""
    user_id = _user_id(message)
    settings = await _load_settings(user_id)
    if settings is None:
        await _show(bot, message, NO_GROUP_HINT)
        return
    await _show_settings(bot, message, settings)


async def _patch(bot, event, fields: dict) -> dict | None:
    user_id = _user_id(event)
    try:
        settings = await api_client.update_notification_settings(
            user_id, fields, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "update_notification_settings")
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "update_notification_settings")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
    await _show_settings(bot, event, settings)
    return {"type": "show_snackbar", "text": "Сохранено"}


async def handle_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")
    payload = callback.payload
    user_id = _user_id(callback)

    if command == "notif:open":
        settings = await _load_settings(user_id)
        if settings is None:
            await _show(bot, callback, NO_GROUP_HINT)
            return None
        await _show_settings(bot, callback, settings)
        return None

    if command == "notif:toggle":
        settings = await _load_settings(user_id)
        if settings is None:
            return {"type": "show_snackbar", "text": NOT_IN_GROUP_TEXT}
        return await _patch(bot, callback, {"enabled": not settings.get("enabled")})

    if command == "notif:overdue":
        settings = await _load_settings(user_id)
        if settings is None:
            return {"type": "show_snackbar", "text": NOT_IN_GROUP_TEXT}
        return await _patch(
            bot,
            callback,
            {"include_overdue": not settings.get("include_overdue")},
        )

    if command == "notif:day":
        settings = await _load_settings(user_id)
        if settings is None:
            return {"type": "show_snackbar", "text": NOT_IN_GROUP_TEXT}
        try:
            day = int(payload.get("day"))
        except (TypeError, ValueError):
            return None
        if day not in NOTIF_DAYS_BEFORE:
            return None
        days = list(settings.get("days_before") or [])
        if day in days:
            days.remove(day)
        else:
            days.append(day)
        return await _patch(bot, callback, {"days_before": sorted(days)})

    if command == "notif:time":
        await _show(
            bot,
            callback,
            "⏰ Выберите время отправки сводки.",
            notification_time_keyboard(),
        )
        return None

    if command == "notif:time_set":
        time_value = str(payload.get("time") or "")
        parsed = parse_time_input(time_value)
        if parsed is None:
            return {"type": "show_snackbar", "text": TIME_INVALID_TEXT}
        return await _patch(bot, callback, {"notify_time": parsed})

    if command == "notif:time_custom":
        bot.fsm.clear(user_id)
        bot.fsm.set_state(user_id, STATE_TIME_INPUT)
        await _show(bot, callback, TIME_PROMPT, notification_time_cancel_keyboard())
        return None

    if command == "notif:tz":
        await _show(
            bot,
            callback,
            "🌍 Выберите часовой пояс.",
            notification_timezone_keyboard(int(payload.get("page") or 0)),
        )
        return None

    if command == "notif:tz_page":
        await _show(
            bot,
            callback,
            "🌍 Выберите часовой пояс.",
            notification_timezone_keyboard(int(payload.get("page") or 0)),
        )
        return None

    if command == "notif:tz_set":
        try:
            minutes = int(payload.get("minutes"))
        except (TypeError, ValueError):
            return None
        return await _patch(
            bot,
            callback,
            {"timezone_offset_minutes": minutes, "timezone_is_manual": True},
        )

    logger.info("Unknown VK notifications callback: %s", command)
    return None


async def handle_state_text(bot, message) -> bool:
    """Ручной ввод времени отправки."""
    user_id = _user_id(message)
    if bot.fsm.get_state(user_id) != STATE_TIME_INPUT:
        return False
    parsed = parse_time_input(message.text or "")
    if parsed is None:
        await _show(
            bot,
            message,
            TIME_INVALID_TEXT,
            notification_time_cancel_keyboard(),
        )
        return True
    bot.fsm.clear(user_id)
    try:
        settings = await api_client.update_notification_settings(
            user_id, {"notify_time": parsed}, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "update_notification_settings")
        await _show(bot, message, _api_error_text(error))
        return True
    except httpx.HTTPError as error:
        _log_error(error, "update_notification_settings")
        await _show(bot, message, SERVICE_UNAVAILABLE_TEXT)
        return True
    await _show_settings(bot, message, settings)
    return True


__all__ = [
    "NOTIFICATION_STATES",
    "STATE_TIME_INPUT",
    "handle_callback",
    "handle_notifications",
    "handle_state_text",
    "parse_time_input",
]
