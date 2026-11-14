"""Расписание группы: просмотр и управление слотами.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.

Читать расписание может любой участник группы: `/schedule` показывает слоты по
дням недели, и клавиатуры в этом случае нет. Правка — только владельцу: кнопки
удаления и добавления появляются лишь у него, а бэкенд независимо отвечает 403
остальным. Добавление предмета двухшаговое: «➕ Добавить предмет» → выбор дня
недели → название предмета текстом (FSM `ScheduleStates.waiting_for_subject`,
выбранный день лежит в данных состояния).
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import WEEKDAY_NAMES, format_schedule
from bot.keyboards import (
    empty_keyboard,
    onboarding_keyboard,
    schedule_cancel_keyboard,
    schedule_weekday_keyboard,
)
from bot.states import ScheduleStates

logger = logging.getLogger("miracle.bot.schedule")

router = Router(name="schedule")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
NOT_IN_GROUP_TEXT = "Вы ещё не в группе."
OWNER_ONLY_TEXT = "Только для владельца"
WEEKDAY_PROMPT_TEXT = "Выберите день недели:"
SUBJECT_PROMPT_TEMPLATE = "День: {day}. Напишите название предмета:"
SUBJECT_EMPTY_TEXT = "Название предмета не может быть пустым. Напишите ещё раз:"
ENTRY_ADDED_TEXT = "Предмет добавлен в расписание."
ENTRY_DELETED_TEXT = "Удалено"
ENTRY_NOT_FOUND_TEXT = "Запись не найдена"
ADD_CANCELLED_TEXT = "Добавление отменено."
MISSING_WEEKDAY_TEXT = "Не понял, на какой день добавить предмет. Откройте /schedule заново."


async def _is_not_command(message: Message) -> bool:
    """Пропустить дальше только название предмета, а не команду (/schedule)."""
    text = (message.text or "").lstrip()
    return not text.startswith("/")


def _error_text(error: ApiError) -> str:
    """Текст для ошибки бэкенда, которая не является ожидаемым 400/403/404."""
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def _log_api_error(error: ApiError, context: str) -> None:
    """400/403/404 — ожидаемые ответы (они не баг), логировать их незачем."""
    if error.status_code not in (400, 403, 404):
        logger.warning(
            "Backend returned %s on %s: %s",
            error.status_code,
            context,
            error.detail,
        )


async def _render_schedule(
    telegram_user_id: int,
    is_owner: bool,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Собрать сообщение с расписанием.

    None, если пользователь не в группе. ApiError и сетевые ошибки
    пробрасываются наружу — их разбирает вызывающий хендлер.
    """
    entries = await api_client.list_schedule(telegram_user_id)
    if entries is None:
        return None
    return format_schedule(entries, is_owner=is_owner)


async def _edit_schedule_message(
    callback: CallbackQuery,
    text: str,
    keyboard: InlineKeyboardMarkup | None,
) -> None:
    """Перерисовать сообщение с расписанием."""
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise


@router.message(Command("schedule"))
async def handle_schedule(message: Message, state: FSMContext) -> None:
    """Показать расписание группы по дням недели."""
    # Команда всегда начинает заново: незавершённое добавление предмета
    # сбрасываем, иначе следующий текст ушёл бы в старое состояние.
    await state.clear()

    try:
        group = await api_client.get_my_group(message.from_user.id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if group is None:
        await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        return

    try:
        rendered = await _render_schedule(
            message.from_user.id, is_owner=bool(group.get("is_owner"))
        )
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if rendered is None:
        await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        return

    text, keyboard = rendered
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data.startswith("sched_del:"))
async def handle_delete_entry(callback: CallbackQuery) -> None:
    """Удалить слот расписания и перерисовать сообщение."""
    try:
        entry_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        await api_client.delete_schedule_entry(callback.from_user.id, entry_id)
    except ApiError as error:
        _log_api_error(error, "delete_schedule_entry")
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        elif error.status_code == 404:
            # Слота нет или он из чужой группы — для пользователя одно и то же.
            await callback.answer(ENTRY_NOT_FOUND_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on delete_schedule_entry: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    try:
        # Кнопки удаления есть только у владельца, поэтому и перерисовываем
        # вид владельца: бэкенд уже подтвердил право этим запросом.
        rendered = await _render_schedule(callback.from_user.id, is_owner=True)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if rendered is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    text, keyboard = rendered
    await _edit_schedule_message(callback, text, keyboard)
    await callback.answer(ENTRY_DELETED_TEXT)


@router.callback_query(F.data == "sched_add:start")
async def handle_add_start(callback: CallbackQuery) -> None:
    """Начать добавление предмета: показать выбор дня недели."""
    try:
        group = await api_client.get_my_group(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if group is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    if not group.get("is_owner"):
        # Кнопки у участника быть не должно, но нажатие могло остаться в
        # истории чата — проверяем и здесь, а не только на бэкенде.
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    await callback.message.edit_text(
        WEEKDAY_PROMPT_TEXT,
        reply_markup=schedule_weekday_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_day:"))
async def handle_weekday_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    """Запомнить день недели и попросить название предмета текстом."""
    try:
        weekday = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    if not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    # Данные пишем до смены состояния: следующий шаг уже читает их из FSM.
    await state.update_data(weekday=weekday)
    await state.set_state(ScheduleStates.waiting_for_subject)

    await callback.message.edit_text(
        SUBJECT_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
        reply_markup=schedule_cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "sched_add:cancel")
async def handle_add_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить добавление предмета и убрать клавиатуру."""
    await state.clear()
    await callback.message.edit_text(
        ADD_CANCELLED_TEXT, reply_markup=empty_keyboard()
    )
    await callback.answer()


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_subject),
    F.text,
    _is_not_command,
)
async def handle_subject_text(message: Message, state: FSMContext) -> None:
    """Название предмета: добавить слот и показать обновлённое расписание."""
    text = (message.text or "").strip()
    if not text:
        # Состояние не сбрасываем: пусть повторит ввод.
        await message.answer(SUBJECT_EMPTY_TEXT)
        return

    data = await state.get_data()
    weekday = data.get("weekday")
    if not isinstance(weekday, int):
        # Состояние выставлено без дня недели (например, FSM пересоздан) —
        # добавить слот некуда, просим начать заново.
        await state.clear()
        await message.answer(MISSING_WEEKDAY_TEXT)
        return

    try:
        await api_client.add_schedule_entry(message.from_user.id, weekday, text)
    except ApiError as error:
        _log_api_error(error, "add_schedule_entry")
        if error.status_code == 400:
            # Имя из одних пробелов: бэкенд не считает его предметом. Просим
            # ввести заново, состояние и выбранный день сохраняем.
            await message.answer(SUBJECT_EMPTY_TEXT)
            return
        await state.clear()
        if error.status_code == 403:
            await message.answer(OWNER_ONLY_TEXT)
        else:
            await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on add_schedule_entry: %s", error)
        await state.clear()
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    # Слот уже создан — дальше только обновляем картинку.
    await state.clear()
    try:
        rendered = await _render_schedule(message.from_user.id, is_owner=True)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await message.answer(ENTRY_ADDED_TEXT)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await message.answer(ENTRY_ADDED_TEXT)
        return

    if rendered is None:
        await message.answer(ENTRY_ADDED_TEXT)
        return

    text_out, keyboard = rendered
    await message.answer(
        f"{ENTRY_ADDED_TEXT}\n\n{text_out}",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
