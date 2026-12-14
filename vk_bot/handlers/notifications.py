"""Раздел «Уведомления» VK-бота (Шаг 27.4, паритет — Шаг 28.6).

Экран и поток совпадают с Telegram-ботом (`bot/handlers/notifications.py`):
единый экран настроек, подменю времени и часового пояса, ручной ввод времени.
Значения — один контракт бэкенда, поэтому тексты собирает
`vk_bot.formatting.format_notification_settings`.

VK ограничивает inline-клавиатуру 10 кнопками и 6 рядами, поэтому часовые
пояса разбиты на две страницы — это единственное транспортное отличие.
Ошибки типизированы как в TG: 5xx и сеть — «сервис недоступен», остальное —
общий текст; «вы не в группе» здесь не используется, настройки личные.
"""

from __future__ import annotations

import logging
import re

import httpx

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import TEXT_EXPECTED_HINT
from vk_bot import formatting
from vk_bot.keyboards import (
    notification_settings_keyboard,
    notification_time_cancel_keyboard,
    notification_timezone_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.notifications")

STATE_TIME_INPUT = "notif_time_input"
STATE_LEAD_DAYS_INPUT = "notif_lead_days_input"
NOTIFICATION_STATES = frozenset({STATE_TIME_INPUT, STATE_LEAD_DAYS_INPUT})

SERVICE_UNAVAILABLE_TEXT = formatting.SERVICE_UNAVAILABLE_TEXT
GENERIC_ERROR_TEXT = formatting.GENERIC_ERROR_TEXT

TIME_PROMPT = (
    "⏰ Во сколько присылать сводку?\n"
    "Напишите время в формате HH:MM, например 19:30."
)
TIME_INVALID_TEXT = "Не понял время. Напишите в формате HH:MM, например 19:30."
LEAD_DAYS_PROMPT = (
    "📆 За сколько дней до сдачи начинать напоминать?\n"
    "Напишите число от 0 до 30. Например, 7 — и сводка будет приходить "
    "каждый день в выбранное время, пока до сдачи не останется неделя."
)
LEAD_DAYS_INVALID_TEXT = (
    "Не понял число. Напишите целое число от 0 до 30, например 7."
)
TIMEZONE_PROMPT_TEXT = "🌍 Часовой пояс\nВыберите свой пояс:"

# «19:30» или «9:30», ровно как `parse_time_input` Telegram-бота.
_TIME_PATTERN = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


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
    """Тот же выбор текста, что в TG: 5xx — сервис, остальное — общий."""
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def parse_time_input(text: str) -> str | None:
    """Проверить и нормализовать «ЧЧ:ММ»; None — формат неверный."""
    match = _TIME_PATTERN.match(text or "")
    if match is None:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return f"{hours:02d}:{minutes:02d}"


def parse_lead_days_input(text: str) -> int | None:
    """Число дней 0..30 из текста; мусор и выход за границы — None."""
    match = re.match(r"^\s*(\d{1,2})\s*$", text or "")
    if match is None:
        return None
    value = int(match.group(1))
    if not 0 <= value <= 30:
        return None
    return value


async def _load_settings(user_id: int) -> dict:
    """Прочитать настройки; ошибка поднимается вызывающему для текста."""
    return await api_client.get_notification_settings(user_id, platform="vk")


async def _show_settings(bot, event, settings: dict) -> None:
    await _show(
        bot,
        event,
        formatting.format_notification_settings(settings),
        notification_settings_keyboard(settings),
    )


async def _open_settings(bot, event) -> None:
    """Открыть экран настроек — общий вход для команды и callback."""
    try:
        settings = await _load_settings(_user_id(event))
    except ApiError as error:
        _log_error(error, "get_notification_settings")
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "get_notification_settings")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    await _show_settings(bot, event, settings)


async def handle_notifications(bot, message) -> None:
    """Открыть экран настроек уведомлений."""
    await _open_settings(bot, message)


async def _patch(bot, event, fields: dict, toast: str) -> dict | None:
    """PATCH настроек и перерисовка; ответ бэкенда уже содержит состояние."""
    try:
        settings = await api_client.update_notification_settings(
            _user_id(event), fields, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "update_notification_settings")
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "update_notification_settings")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
    await _show_settings(bot, event, settings)
    return {"type": "show_snackbar", "text": toast}


async def _read_for_toggle(bot, event) -> dict | None:
    """Прочитать настройки перед переключением; ошибку показывает snackbar."""
    try:
        return await _load_settings(_user_id(event))
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_notification_settings")
        return None


def _toggle_failed() -> dict:
    return {"type": "show_snackbar", "text": GENERIC_ERROR_TEXT}


async def handle_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")
    payload = callback.payload
    user_id = _user_id(callback)

    if command == "notif:open":
        await _open_settings(bot, callback)
        return None

    if command == "notif:toggle":
        settings = await _read_for_toggle(bot, callback)
        if settings is None:
            return _toggle_failed()
        enabled = not settings.get("enabled")
        return await _patch(
            bot,
            callback,
            {"enabled": enabled},
            "Уведомления включены" if enabled else "Уведомления выключены",
        )

    if command == "notif:overdue":
        settings = await _read_for_toggle(bot, callback)
        if settings is None:
            return _toggle_failed()
        include_overdue = not settings.get("include_overdue")
        return await _patch(
            bot,
            callback,
            {"include_overdue": include_overdue},
            (
                "Просроченные показываются"
                if include_overdue
                else "Просроченные скрыты"
            ),
        )

    if command == "notif:time":
        bot.fsm.clear(user_id)
        bot.fsm.set_state(user_id, STATE_TIME_INPUT)
        await _show(bot, callback, TIME_PROMPT, notification_time_cancel_keyboard())
        return None

    if command == "notif:lead_days":
        bot.fsm.clear(user_id)
        bot.fsm.set_state(user_id, STATE_LEAD_DAYS_INPUT)
        await _show(
            bot,
            callback,
            LEAD_DAYS_PROMPT,
            notification_time_cancel_keyboard(),
        )
        return None

    if command == "notif:time_set":
        parsed = parse_time_input(str(payload.get("time") or ""))
        if parsed is None:
            return {"type": "show_snackbar", "text": GENERIC_ERROR_TEXT}
        return await _patch(bot, callback, {"notify_time": parsed}, "Время сохранено")

    if command == "notif:time_custom":
        bot.fsm.clear(user_id)
        bot.fsm.set_state(user_id, STATE_TIME_INPUT)
        await _show(bot, callback, TIME_PROMPT, notification_time_cancel_keyboard())
        return None

    if command == "notif:tz":
        try:
            page = int(payload.get("page") or 0)
        except (TypeError, ValueError):
            page = 0
        await _show(
            bot,
            callback,
            TIMEZONE_PROMPT_TEXT,
            notification_timezone_keyboard(page),
        )
        return None

    if command == "notif:tz_set":
        try:
            minutes = int(payload.get("minutes"))
        except (TypeError, ValueError):
            return {"type": "show_snackbar", "text": GENERIC_ERROR_TEXT}
        # Ручной режим включает сам бэкенд: отдельный флаг не нужен.
        return await _patch(
            bot,
            callback,
            {"timezone_offset_minutes": minutes},
            "Часовой пояс сохранён",
        )

    logger.info("Unknown VK notifications callback: %s", command)
    return None


async def handle_state_text(bot, message) -> bool:
    """Ручной ввод времени отправки или числа дней до сдачи."""
    user_id = _user_id(message)
    state = bot.fsm.get_state(user_id)
    if state not in NOTIFICATION_STATES:
        return False

    if state == STATE_TIME_INPUT:
        parsed = parse_time_input(message.text or "")
        if parsed is None:
            await _show(
                bot,
                message,
                TIME_INVALID_TEXT,
                notification_time_cancel_keyboard(),
            )
            return True
        fields = {"notify_time": parsed}
    else:
        parsed = parse_lead_days_input(message.text or "")
        if parsed is None:
            await _show(
                bot,
                message,
                LEAD_DAYS_INVALID_TEXT,
                notification_time_cancel_keyboard(),
            )
            return True
        fields = {"lead_days": parsed}

    bot.fsm.clear(user_id)
    try:
        settings = await api_client.update_notification_settings(
            user_id, fields, platform="vk"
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


async def handle_state_media(bot, message) -> bool:
    """Медиа вместо текста: просим текст, состояние сохраняем (как в TG)."""
    if bot.fsm.get_state(_user_id(message)) not in NOTIFICATION_STATES:
        return False
    await _show(bot, message, TEXT_EXPECTED_HINT, notification_time_cancel_keyboard())
    return True


__all__ = [
    "GENERIC_ERROR_TEXT",
    "LEAD_DAYS_INVALID_TEXT",
    "LEAD_DAYS_PROMPT",
    "NOTIFICATION_STATES",
    "SERVICE_UNAVAILABLE_TEXT",
    "STATE_LEAD_DAYS_INPUT",
    "STATE_TIME_INPUT",
    "TIME_INVALID_TEXT",
    "TIME_PROMPT",
    "handle_callback",
    "handle_notifications",
    "handle_state_media",
    "handle_state_text",
    "parse_lead_days_input",
    "parse_time_input",
]
