"""Экран настроек уведомлений о дедлайнах (Шаг 24.2a).

Настройки личные: их видит и меняет любой участник группы (владелец и
обычный участник равны). Вход — `/notifications`, кнопка `🔔 Уведомления` на
экране группы и кнопка `🔔 Настройки` под присланной сводкой.

Каждое переключение сразу уходит на бэкенд (`PATCH /notifications/settings`)
и перерисовывает экран: отдельной кнопки «Сохранить» нет, состояние всегда
показано текущим. Ручной ввод времени — единственный шаг с FSM
(`NotificationStates.waiting_for_time`); неверный формат состояние НЕ
сбрасывает, чтобы пользователь просто повторил ввод.
"""

from __future__ import annotations

import logging
import re

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    TEXT_EXPECTED_HINT,
    format_notification_settings,
)
from bot.handlers import homework as homework_handlers
from bot.keyboards import (
    NOTIF_LEAD_DAYS_CALLBACK,
    NOTIF_OPEN_CALLBACK,
    NOTIF_OPEN_LIST_CALLBACK,
    NOTIF_SET_TZ_CALLBACK_PREFIX,
    NOTIF_TIME_CALLBACK,
    NOTIF_TIME_CUSTOM_CALLBACK,
    NOTIF_TOGGLE_ENABLED_CALLBACK,
    NOTIF_TOGGLE_OVERDUE_CALLBACK,
    NOTIF_TZ_CALLBACK,
    notification_settings_keyboard,
    notification_time_cancel_keyboard,
    notification_timezone_keyboard,
)
from bot.states import NotificationStates

logger = logging.getLogger("miracle.bot.notifications")

router = Router(name="notifications")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
TIME_PROMPT_TEXT = (
    "⏰ Во сколько присылать сводку?\n"
    "Напишите время в формате <code>HH:MM</code>, например <code>19:30</code>."
)
TIME_INVALID_TEXT = (
    "Не понял время. Напишите в формате <code>HH:MM</code>, "
    "например <code>19:30</code>."
)
LEAD_DAYS_PROMPT_TEXT = (
    "📆 За сколько дней до сдачи начинать напоминать?\n"
    "Напишите число от 0 до 30. Например, <code>7</code> — и сводка будет "
    "приходить каждый день в выбранное время, пока до сдачи не останется "
    "неделя."
)
LEAD_DAYS_INVALID_TEXT = (
    "Не понял число. Напишите целое число от 0 до 30, например <code>7</code>."
)
TIMEZONE_PROMPT_TEXT = "🌍 <b>Часовой пояс</b>\nВыберите свой пояс:"

# «19:30» или «9:30»: час может быть без ведущего нуля.
TIME_INPUT_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


def _error_text(error: ApiError) -> str:
    return SERVICE_UNAVAILABLE_TEXT if error.status_code >= 500 else GENERIC_ERROR_TEXT


def parse_time_input(text: str) -> str | None:
    """Разобрать введённое время в `HH:MM`; мусор — None.

    Принимает `HH:MM` и `H:MM`, нормализует час до двух цифр. Часы 0–23,
    минуты 0–59: «25:00» — не время, и подставлять его в настройки нельзя.
    """
    match = TIME_INPUT_RE.match(text or "")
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


async def _edit(
    callback: CallbackQuery, text: str, keyboard: InlineKeyboardMarkup
) -> None:
    """Перерисовать сообщение, не падая на идентичном тексте."""
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error):
            raise


async def _show_settings(message: Message, telegram_user_id: int) -> None:
    """Отправить экран настроек новым сообщением (команда, ручной ввод)."""
    try:
        settings = await api_client.get_notification_settings(telegram_user_id)
    except ApiError as error:
        logger.warning(
            "Backend returned %s on notification settings: %s",
            error.status_code,
            error.detail,
        )
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on notification settings: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    await message.answer(
        format_notification_settings(settings),
        parse_mode="HTML",
        reply_markup=notification_settings_keyboard(settings),
    )


async def _render_settings(callback: CallbackQuery, toast: str | None = None) -> None:
    """Перечитать настройки и перерисовать экран (после любого переключения)."""
    try:
        settings = await api_client.get_notification_settings(callback.from_user.id)
    except ApiError as error:
        logger.warning(
            "Backend returned %s on notification refresh: %s",
            error.status_code,
            error.detail,
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on notification refresh: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if toast is not None:
        await callback.answer(toast)
    else:
        await callback.answer()
    await _edit(
        callback,
        format_notification_settings(settings),
        notification_settings_keyboard(settings),
    )


async def _patch_and_render(
    callback: CallbackQuery, fields: dict, toast: str
) -> None:
    """PATCH настроек и перерисовка; ответ бэкенда уже содержит новое состояние."""
    try:
        settings = await api_client.update_notification_settings(
            callback.from_user.id, fields
        )
    except ApiError as error:
        logger.warning(
            "Backend returned %s on notification update: %s",
            error.status_code,
            error.detail,
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on notification update: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await callback.answer(toast)
    await _edit(
        callback,
        format_notification_settings(settings),
        notification_settings_keyboard(settings),
    )


@router.message(Command("notifications"))
async def handle_notifications_command(message: Message, state: FSMContext) -> None:
    """`/notifications` — экран настроек напоминаний."""
    await state.clear()
    await _show_settings(message, message.from_user.id)


@router.callback_query(F.data == NOTIF_OPEN_CALLBACK)
async def handle_notifications_open(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Открыть/вернуть экран настроек (с группы или под сводкой)."""
    await state.clear()
    await _render_settings(callback)


@router.callback_query(F.data == NOTIF_OPEN_LIST_CALLBACK)
async def handle_notifications_open_list(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«📋 Открыть задания» под сводкой — актуальный список ДЗ."""
    await state.clear()
    await callback.answer()
    await homework_handlers._send_homework_list(
        callback.message,
        include_archived=False,
        user_id=callback.from_user.id,
    )


@router.callback_query(F.data == NOTIF_TOGGLE_ENABLED_CALLBACK)
async def handle_toggle_enabled(callback: CallbackQuery) -> None:
    """Включить/выключить уведомления целиком."""
    try:
        settings = await api_client.get_notification_settings(callback.from_user.id)
    except (ApiError, httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Cannot read notification settings: %s", error)
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    await _patch_and_render(
        callback,
        {"enabled": not settings.get("enabled")},
        "Уведомления включены" if not settings.get("enabled") else "Уведомления выключены",
    )


@router.callback_query(F.data == NOTIF_TOGGLE_OVERDUE_CALLBACK)
async def handle_toggle_overdue(callback: CallbackQuery) -> None:
    """Показывать/скрывать просроченные задания в сводке."""
    try:
        settings = await api_client.get_notification_settings(callback.from_user.id)
    except (ApiError, httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Cannot read notification settings: %s", error)
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    include_overdue = not settings.get("include_overdue")
    await _patch_and_render(
        callback,
        {"include_overdue": include_overdue},
        "Просроченные показываются" if include_overdue else "Просроченные скрыты",
    )


@router.callback_query(F.data == NOTIF_TIME_CALLBACK)
async def handle_time_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Отдельный экран ручного ввода времени."""
    await state.set_state(NotificationStates.waiting_for_time)
    await callback.answer()
    await _edit(callback, TIME_PROMPT_TEXT, notification_time_cancel_keyboard())


@router.callback_query(F.data == NOTIF_LEAD_DAYS_CALLBACK)
async def handle_lead_days_menu(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Отдельный экран ручного ввода числа дней до сдачи."""
    await state.set_state(NotificationStates.waiting_for_lead_days)
    await callback.answer()
    await _edit(callback, LEAD_DAYS_PROMPT_TEXT, notification_time_cancel_keyboard())


@router.callback_query(F.data.startswith("notif:set_time:"))
async def handle_time_preset(callback: CallbackQuery) -> None:
    """Выбрать время из пресетов."""
    preset = callback.data.split(":", 2)[2]
    normalized = parse_time_input(preset)
    if normalized is None:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    await _patch_and_render(callback, {"notify_time": normalized}, "Время сохранено")


@router.callback_query(F.data == NOTIF_TIME_CUSTOM_CALLBACK)
async def handle_time_custom(callback: CallbackQuery, state: FSMContext) -> None:
    """Перейти к ручному вводу времени: ждём `HH:MM` текстом."""
    await state.set_state(NotificationStates.waiting_for_time)
    await callback.answer()
    await _edit(callback, TIME_PROMPT_TEXT, notification_time_cancel_keyboard())


@router.message(NotificationStates.waiting_for_time, F.text)
async def handle_time_input(message: Message, state: FSMContext) -> None:
    """Принять время текстом; при ошибке формата попросить повторить.

    Состояние сбрасывается только после успешного сохранения: иначе опечатка
    выкидывала бы пользователя из диалога, и он не понял бы, что произошло.
    """
    normalized = parse_time_input(message.text or "")
    if normalized is None:
        await message.answer(
            TIME_INVALID_TEXT,
            parse_mode="HTML",
            reply_markup=notification_time_cancel_keyboard(),
        )
        return

    try:
        await api_client.update_notification_settings(
            message.from_user.id, {"notify_time": normalized}
        )
    except ApiError as error:
        logger.warning(
            "Backend returned %s on custom notification time: %s",
            error.status_code,
            error.detail,
        )
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on custom notification time: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    await state.clear()
    await _show_settings(message, message.from_user.id)


@router.message(NotificationStates.waiting_for_lead_days, F.text)
async def handle_lead_days_input(message: Message, state: FSMContext) -> None:
    """Принять число дней 0..30; при ошибке попросить повторить."""
    lead_days = parse_lead_days_input(message.text or "")
    if lead_days is None:
        await message.answer(
            LEAD_DAYS_INVALID_TEXT,
            parse_mode="HTML",
            reply_markup=notification_time_cancel_keyboard(),
        )
        return

    try:
        await api_client.update_notification_settings(
            message.from_user.id, {"lead_days": lead_days}
        )
    except ApiError as error:
        logger.warning(
            "Backend returned %s on lead days: %s",
            error.status_code,
            error.detail,
        )
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on lead days: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    await state.clear()
    await _show_settings(message, message.from_user.id)


@router.message(NotificationStates.waiting_for_time, ~F.text)
@router.message(NotificationStates.waiting_for_lead_days, ~F.text)
async def handle_time_media(message: Message) -> None:
    """Медиа вместо текста: просим текст, состояние сохраняем."""
    await message.answer(
        TEXT_EXPECTED_HINT,
        reply_markup=notification_time_cancel_keyboard(),
    )


@router.callback_query(F.data == NOTIF_TZ_CALLBACK)
async def handle_timezone_menu(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Подменю выбора часового пояса."""
    await state.clear()
    await callback.answer()
    await _edit(callback, TIMEZONE_PROMPT_TEXT, notification_timezone_keyboard())


@router.callback_query(F.data.startswith(NOTIF_SET_TZ_CALLBACK_PREFIX))
async def handle_set_timezone(callback: CallbackQuery) -> None:
    """Сохранить ручной часовой пояс и вернуться в экран настроек."""
    raw_minutes = callback.data[len(NOTIF_SET_TZ_CALLBACK_PREFIX) :]
    try:
        minutes = int(raw_minutes)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    await _patch_and_render(
        callback, {"timezone_offset_minutes": minutes}, "Часовой пояс сохранён"
    )


__all__ = [
    "router",
    "parse_time_input",
    "parse_lead_days_input",
    "TIME_INVALID_TEXT",
    "TIME_PROMPT_TEXT",
    "LEAD_DAYS_INVALID_TEXT",
    "LEAD_DAYS_PROMPT_TEXT",
]
