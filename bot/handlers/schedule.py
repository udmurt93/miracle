"""Расписание группы: просмотр и управление слотами.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.

Читать расписание может любой участник группы: `/schedule` показывает слоты по
дням недели, и клавиатуры в этом случае нет. Правка — только владельцу: кнопки
удаления, добавления и переключения режима появляются лишь у него, а бэкенд
независимо отвечает 403 остальным.

Добавление предмета двухшаговое: «➕ Добавить предмет» → выбор дня недели →
название предмета текстом (FSM `ScheduleStates.waiting_for_subject`, выбранный
день лежит в данных состояния). В режиме «две недели» между днём и предметом
появляется третий шаг — тип недели (`every`/`odd`/`even`), иначе «физру по
чётным» было бы не добавить.

Режим расписания — свойство группы, поэтому он читается из статуса группы
(`GET /groups/me`) вместе с чётностью идущей недели, а не выводится ботом: у
якоря чётности одно правило на весь проект, и второй его копии в боте нет.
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
from bot.formatting import (
    PARITY_EVEN,
    PARITY_ODD,
    SCHEDULE_MODE_BIWEEKLY,
    SCHEDULE_MODE_WEEKLY,
    WEEKDAY_NAMES,
    WEEK_TYPE_EVEN,
    WEEK_TYPE_EVERY,
    WEEK_TYPE_ODD,
    format_schedule,
)
from bot.keyboards import (
    empty_keyboard,
    onboarding_keyboard,
    schedule_cancel_keyboard,
    schedule_parity_keyboard,
    schedule_week_type_keyboard,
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
# В режиме «две недели» между днём и предметом выбирается тип недели.
WEEK_TYPE_PROMPT_TEMPLATE = "День: {day}. На какой неделе проходит предмет?"
SUBJECT_PROMPT_WITH_TYPE_TEMPLATE = (
    "День: {day} ({week_type}). Напишите название предмета:"
)
WEEK_TYPE_LABELS = {
    WEEK_TYPE_EVERY: "каждую неделю",
    WEEK_TYPE_ODD: "нечётная",
    WEEK_TYPE_EVEN: "чётная",
}
PARITY_PROMPT_TEXT = "Какая неделя идёт сейчас?"
MODE_UPDATED_TEXT = "Режим обновлён"
WEEKLY_MODE_TEXT = "Включён режим одной недели"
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


def _group_schedule_mode(group: dict) -> str:
    """Режим расписания из статуса группы.

    `.get` с дефолтом, а не `group["schedule_mode"]`: старые ответы и моки без
    этого ключа должны вести себя как еженедельное расписание, а не падать.
    """
    return group.get("schedule_mode") or SCHEDULE_MODE_WEEKLY


def _group_week_parity(group: dict) -> str | None:
    """Чётность идущей недели из статуса группы (None в режиме одной недели)."""
    return group.get("current_week_parity")


async def _render_schedule(
    telegram_user_id: int,
    is_owner: bool,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Собрать сообщение с расписанием.

    None, если пользователь не в группе. ApiError и сетевые ошибки
    пробрасываются наружу — их разбирает вызывающий хендлер.
    """
    entries = await api_client.list_schedule(telegram_user_id)
    if entries is None:
        return None
    return format_schedule(
        entries,
        is_owner=is_owner,
        schedule_mode=schedule_mode,
        current_week_parity=current_week_parity,
    )


async def _render_current_schedule(
    telegram_user_id: int, is_owner: bool
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Свежий вид расписания: режим и чётность берём из статуса группы.

    Нужен там, где под рукой нет статуса (после удаления или добавления слота):
    без него шапка «2 недели» пропала бы, хотя режим группы не изменился.
    """
    group = await api_client.get_my_group(telegram_user_id)
    if group is None:
        return None
    return await _render_schedule(
        telegram_user_id,
        is_owner=is_owner,
        schedule_mode=_group_schedule_mode(group),
        current_week_parity=_group_week_parity(group),
    )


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
            message.from_user.id,
            is_owner=bool(group.get("is_owner")),
            schedule_mode=_group_schedule_mode(group),
            current_week_parity=_group_week_parity(group),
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
        # вид владельца: бэкенд уже подтвердил право этим запросом. Режим и
        # чётность перечитываем из статуса группы — иначе шапка «2 недели»
        # пропала бы из сообщения после удаления слота.
        rendered = await _render_current_schedule(callback.from_user.id, is_owner=True)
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
async def handle_add_start(callback: CallbackQuery, state: FSMContext) -> None:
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

    # Режим запоминаем на входе: от него зависит, спросить ли тип недели после
    # выбора дня. Перечитывать статус на следующем шаге незачем.
    await state.update_data(schedule_mode=_group_schedule_mode(group))
    # Состояние ставим сразу после кнопки «Добавить»: иначе текст, присланный
    # до выбора дня, попал бы в homework-хендлер (он ловит StateFilter(None))
    # и запустил разбор домашнего задания вместо расписания.
    await state.set_state(ScheduleStates.waiting_for_weekday)

    await callback.message.edit_text(
        WEEKDAY_PROMPT_TEXT,
        reply_markup=schedule_weekday_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_day:"))
async def handle_weekday_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    """Запомнить день недели и спросить тип недели либо название предмета."""
    try:
        weekday = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    if not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    data = await state.get_data()
    schedule_mode = data.get("schedule_mode") or SCHEDULE_MODE_WEEKLY

    # Данные пишем до смены состояния: следующий шаг уже читает их из FSM.
    await state.update_data(weekday=weekday)

    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        # Тип недели — отдельный шаг: без него «физра по чётным» неотличима от
        # обычной пары. Состояние ставим, чтобы свободный текст на этом шаге
        # не ушёл в разбор ДЗ.
        await state.update_data(week_type=None)
        await state.set_state(ScheduleStates.waiting_for_week_type)
        await callback.message.edit_text(
            WEEK_TYPE_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
            reply_markup=schedule_week_type_keyboard(),
        )
        await callback.answer()
        return

    # В одну неделю тип всегда every: odd/even бэкенд отклонил бы с 400.
    await state.update_data(week_type=WEEK_TYPE_EVERY)
    await state.set_state(ScheduleStates.waiting_for_subject)

    await callback.message.edit_text(
        SUBJECT_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
        reply_markup=schedule_cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_wtype:"))
async def handle_week_type_chosen(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Запомнить тип недели и попросить название предмета текстом."""
    week_type = callback.data.split(":", 1)[1]
    if week_type not in WEEK_TYPE_LABELS:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    data = await state.get_data()
    weekday = data.get("weekday")
    if not isinstance(weekday, int) or not 0 <= weekday < len(WEEKDAY_NAMES):
        # Состояние потерялось (например, FSM пересоздан) — начинаем заново.
        await state.clear()
        await callback.answer(MISSING_WEEKDAY_TEXT, show_alert=True)
        return

    await state.update_data(week_type=week_type)
    await state.set_state(ScheduleStates.waiting_for_subject)

    await callback.message.edit_text(
        SUBJECT_PROMPT_WITH_TYPE_TEMPLATE.format(
            day=WEEKDAY_NAMES[weekday],
            week_type=WEEK_TYPE_LABELS[week_type],
        ),
        reply_markup=schedule_cancel_keyboard(),
    )
    await callback.answer()


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_weekday),
    F.text,
    _is_not_command,
)
async def handle_weekday_step_text(message: Message) -> None:
    """Текст на шаге выбора дня: напомнить про кнопки, а не разбирать ДЗ."""
    await message.answer(
        WEEKDAY_PROMPT_TEXT, reply_markup=schedule_weekday_keyboard()
    )


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_week_type),
    F.text,
    _is_not_command,
)
async def handle_week_type_step_text(message: Message, state: FSMContext) -> None:
    """Текст на шаге выбора типа недели: напомнить про кнопки."""
    data = await state.get_data()
    weekday = data.get("weekday")
    if not isinstance(weekday, int) or not 0 <= weekday < len(WEEKDAY_NAMES):
        await state.clear()
        await message.answer(MISSING_WEEKDAY_TEXT)
        return

    await message.answer(
        WEEK_TYPE_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
        reply_markup=schedule_week_type_keyboard(),
    )


@router.callback_query(F.data == "sched_add:cancel")
async def handle_add_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить добавление предмета (или выбор режима) и убрать клавиатуру."""
    await state.clear()
    await callback.message.edit_text(
        ADD_CANCELLED_TEXT, reply_markup=empty_keyboard()
    )
    await callback.answer()


# --- режим расписания ---


@router.callback_query(F.data == "sched_mode:biweekly")
async def handle_mode_biweekly(callback: CallbackQuery, state: FSMContext) -> None:
    """Включить «две недели»: сначала спрашиваем, какая неделя идёт сейчас."""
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
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    # Пока ждём выбора чётности, свободный текст не должен уходить в разбор ДЗ.
    await state.set_state(ScheduleStates.waiting_for_parity)
    await callback.message.edit_text(
        PARITY_PROMPT_TEXT,
        reply_markup=schedule_parity_keyboard(),
    )
    await callback.answer()


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_parity),
    F.text,
    _is_not_command,
)
async def handle_parity_step_text(message: Message) -> None:
    """Текст на шаге выбора чётности: напомнить про кнопки."""
    await message.answer(
        PARITY_PROMPT_TEXT, reply_markup=schedule_parity_keyboard()
    )


@router.callback_query(F.data.startswith("sched_parity:"))
async def handle_parity_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    """Включить «две недели» с выбранной чётностью текущей недели."""
    parity = callback.data.split(":", 1)[1]
    if parity not in (PARITY_ODD, PARITY_EVEN):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        mode_result = await api_client.set_schedule_mode(
            callback.from_user.id,
            SCHEDULE_MODE_BIWEEKLY,
            current_week_parity=parity,
        )
    except ApiError as error:
        _log_api_error(error, "set_schedule_mode")
        await state.clear()
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_schedule_mode: %s", error)
        await state.clear()
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await state.clear()
    try:
        entries = await api_client.list_schedule(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if entries is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    # Режим и чётность берём из ответа бэкенда: он и есть точка правды.
    text, keyboard = format_schedule(
        entries,
        is_owner=True,
        schedule_mode=mode_result.get("schedule_mode") or SCHEDULE_MODE_BIWEEKLY,
        current_week_parity=mode_result.get("current_week_parity"),
    )
    await _edit_schedule_message(callback, text, keyboard)
    await callback.answer(MODE_UPDATED_TEXT)


@router.callback_query(F.data == "sched_mode:weekly")
async def handle_mode_weekly(callback: CallbackQuery, state: FSMContext) -> None:
    """Вернуть режим одной недели.

    Слоты `odd`/`even` при этом не удаляются (решение 13.1), поэтому в
    перерисованном расписании появляется пояснение, что в сроках они больше
    не участвуют.
    """
    try:
        await api_client.set_schedule_mode(
            callback.from_user.id, SCHEDULE_MODE_WEEKLY
        )
    except ApiError as error:
        _log_api_error(error, "set_schedule_mode")
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_schedule_mode: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    # Незавершённый выбор чётности больше не актуален: режим уже переключён.
    await state.clear()
    try:
        entries = await api_client.list_schedule(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if entries is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    text, keyboard = format_schedule(
        entries,
        is_owner=True,
        schedule_mode=SCHEDULE_MODE_WEEKLY,
        current_week_parity=None,
    )
    await _edit_schedule_message(callback, text, keyboard)
    await callback.answer(WEEKLY_MODE_TEXT)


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

    # В режиме одной недели тип всегда every: значение кладётся ещё на шаге
    # выбора дня, здесь остаётся только дефолт для старых состояний.
    week_type = data.get("week_type") or WEEK_TYPE_EVERY

    try:
        await api_client.add_schedule_entry(
            message.from_user.id, weekday, text, week_type=week_type
        )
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

    # Слот уже создан — дальше только обновляем картинку. Режим и чётность
    # перечитываем из статуса группы: иначе шапка «2 недели» пропала бы.
    await state.clear()
    try:
        rendered = await _render_current_schedule(message.from_user.id, is_owner=True)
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
