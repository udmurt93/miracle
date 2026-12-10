"""Расписание: просмотр по дням и настройка общего/личного расписания.

Хендлеры не ходят в бэкенд напрямую — только через `bot/api_client`.

Новый UX (Шаг 14.3а) разделяет просмотр и настройку:

* Просмотр — `/schedule` и 4 вкладки периода: «Сегодня» / «Завтра» /
  «Эта неделя» / «Следующая неделя» (`sched_view:*`). Для дня показываем
  пары и привязанные к ним задания по сроку, а задания без пары — блоком
  «Вне пар». Недельные вкладки считают реальные даты Пн–Вс и в режиме двух
  недель показывают только пары своей чётности. Кнопок удаления здесь нет.
* Настройка — `⚙️ Настроить` (`sched_cfg`), затем выбор области: общее
  расписание группы (только владелец) или личное расписание участника.
  Внутри — правка пар по дням, копирование общего расписания в личное и
  сброс личного.

Личное расписание перекрывает общее целиком; какая область действует,
бэкенд решает сам, а бот лишь передаёт `scope`. Режим расписания и чётность
недели — свойства группы: читаем их из `GET /groups/me`, чтобы правило якоря
чётности не дублировалось в боте.

Импорт (Шаг 14.3б) — отдельная ветка: фото/CSV/XLSX/текст уходят в
`POST /schedule/draft` (read-only), предпросмотр показывает распознанные пары,
а запись происходит только по кнопке через `POST /schedule/bulk` — с выбором
«Дополнить» или «Заменить целиком». С Шага 22.2 альбом из нескольких фото
или документов собирается в буфер и разбирается ОДНИМ запросом с `files=[...]`.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
from datetime import date, timedelta

import httpx
from aiogram import F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    PARITY_EVEN,
    PARITY_ODD,
    SCHEDULE_BACK_CALLBACK,
    SCHEDULE_DAY_FILL_ADDED_TEMPLATE,
    SCHEDULE_DAY_FILL_EMPTY_TEXT,
    SCHEDULE_DAY_FILL_PROMPT_BIWEEKLY,
    SCHEDULE_DAY_FILL_PROMPT_WEEKLY,
    SCHEDULE_MODE_BIWEEKLY,
    SCHEDULE_MODE_WEEKLY,
    SCHEDULE_NAV_NEXT_WEEK,
    SCHEDULE_NAV_THIS_WEEK,
    SCHEDULE_NAV_TODAY,
    SCHEDULE_NAV_TOMORROW,
    WEEKDAY_NAMES,
    WEEK_TYPE_EVEN,
    WEEK_TYPE_EVERY,
    WEEK_TYPE_ODD,
    TEXT_EXPECTED_HINT,
    format_schedule,
    format_schedule_day,
    format_schedule_day_edit,
    format_schedule_day_edit_view,
    format_schedule_day_fill_preview,
    format_schedule_delete_confirm,
    format_schedule_draft,
    format_schedule_empty,
    format_schedule_manage_text,
    format_schedule_mode_menu,
    format_schedule_parity_prompt,
    normalize_schedule_view,
)
from bot.keyboards import (
    MAIN_MENU_BUTTONS,
    empty_keyboard,
    onboarding_keyboard,
    schedule_cancel_keyboard,
    schedule_clear_confirm_keyboard,
    schedule_day_fill_preview_keyboard,
    schedule_delete_confirm_keyboard,
    schedule_edit_weekdays_keyboard,
    schedule_import_discard_confirm_keyboard,
    schedule_import_input_keyboard,
    schedule_import_replace_confirm_keyboard,
    schedule_manage_keyboard,
    schedule_mode_keyboard,
    schedule_parity_keyboard,
    schedule_scope_choice_keyboard,
    schedule_week_type_keyboard,
)
from bot.states import ScheduleStates
from bot_shared.texts import (
    NOT_IN_GROUP_TEXT,
    OWNER_ONLY_TEXT,
    SCHEDULE_CLEAR_CONFIRM_TEXT,
    SCHEDULE_IMPORT_CANCELLED_TEXT,
    SCHEDULE_IMPORT_DISCARD_CONFIRM_TEXT,
    SCHEDULE_IMPORT_EMPTY_TEXT,
    SCHEDULE_IMPORT_OTHER_MEDIA_TEXT,
    SCHEDULE_IMPORT_PARSE_ERROR_TEXT,
    SCHEDULE_IMPORT_PROMPT_TEMPLATE,
    SCHEDULE_IMPORT_REPLACE_CONFIRM_TEXT,
    SCHEDULE_IMPORT_SAVED_TOAST,
    SCHEDULE_IMPORT_SCOPE_LOCKED_TEXT,
    SCHEDULE_IMPORT_STALE_TEXT,
    SCHEDULE_SCOPE_GROUP_LABEL,
    SCHEDULE_SCOPE_PERSONAL_LABEL,
)

logger = logging.getLogger("miracle.bot.schedule")

router = Router(name="schedule")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
SUBJECT_PROMPT_WITH_TYPE_TEMPLATE = (
    "День: {day} ({week_type}). Напишите название предмета:"
)
SUBJECT_PROMPT_SINGLE_TEMPLATE = "День: {day}. Напишите название предмета:"
WEEK_TYPE_PROMPT_TEMPLATE = "День: {day}. На какой неделе проходит предмет?"
WEEK_TYPE_LABELS = {
    WEEK_TYPE_EVERY: "каждую неделю",
    WEEK_TYPE_ODD: "нечётная",
    WEEK_TYPE_EVEN: "чётная",
}
MODE_UPDATED_TEXT = "Режим обновлён"
WEEKLY_MODE_TEXT = "Включён режим одной недели"
SUBJECT_EMPTY_TEXT = "Название предмета не может быть пустым. Напишите ещё раз:"
ENTRY_DELETED_TEXT = "Удалено"
ENTRY_NOT_FOUND_TEXT = "Запись не найдена"
ADD_CANCELLED_TEXT = "Добавление отменено."
SCHEDULE_DAY_ADDED_TEXT = "✅ Пара добавлена."
MISSING_WEEKDAY_TEXT = (
    "Не понял, на какой день добавить предмет. Откройте /schedule заново."
)
MISSING_SCOPE_TEXT = (
    "Не понял, какое расписание менять. Откройте /schedule заново."
)
CFG_TITLE_TEXT = "⚙️ <b>Настройка расписания</b>\n\nВыберите, что настроить:"
COPY_DONE_TEXT = "Личное расписание создано"
CLEAR_DONE_TEXT = "Личное расписание сброшено"
GROUP_SCHEDULE_EMPTY_TEXT = "Общее расписание пустое"
WEEKDAY_PROMPT_TEXT = "Выберите день недели:"

SCOPES = ("group", "personal")

# --- импорт расписания (Шаг 14.3б) ---

# Лимит размера файла совпадает с бэкендом (10 МБ): проверяем в боте, чтобы
# не гонять мегабайты по сети ради 413.
MAX_SCHEDULE_FILE_BYTES = 10 * 1024 * 1024
SUPPORTED_SCHEDULE_EXTENSIONS = {
    ".csv",
    ".xlsx",
    # .xls пропускаем до бэкенда: он вернёт понятный 400 «пересохраните в .xlsx»,
    # и бот покажет эту подсказку. Отказом в боте мы бы потеряли причину.
    ".xls",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}
# Mime по расширению: нужен, когда Telegram не прислал свой.
SCHEDULE_DOCUMENT_MIME_TYPES = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
SCHEDULE_XLS_FORMAT_TEXT = (
    "Формат .xls не поддерживается. Пересохраните файл в .xlsx или .csv "
    "и отправьте снова."
)
SCHEDULE_FILE_TOO_LARGE_TEXT = "Файл слишком большой (максимум 10 МБ)."
SCHEDULE_UNSUPPORTED_FORMAT_TEXT = (
    "Поддерживаются только фото (JPG, PNG, WEBP) и таблицы (CSV, XLSX)."
)
# Альбом в одном сообщении (Шаг 22.2): расписание часто фотографируют
# несколькими кадрами. Лимиты те же, что у бэкенда для одного черновика.
MAX_SCHEDULE_ALBUM_FILES = 10
SCHEDULE_ALBUM_TOO_MANY_TEXT = (
    "Слишком много файлов в одном сообщении (максимум 10). "
    "Отправьте меньше фото или файлов."
)
# Задержка сбора частей альбома: Telegram присылает их отдельными апдейтами
# почти одновременно. Константа вынесена, чтобы тесты ставили 0.0.
ALBUM_COLLECT_DELAY = 0.7
SCHEDULE_IMPORT_DOWNLOAD_ERROR_TEXT = (
    "Не удалось получить файл. Попробуйте отправить его ещё раз."
)
SCHEDULE_IMPORT_UNAVAILABLE_TEXT = (
    "Сервис распознавания временно недоступен, попробуйте позже."
)

# Какую дату показывает каждая вкладка просмотра.
VIEW_OFFSETS = {
    SCHEDULE_NAV_TODAY: 0,
    SCHEDULE_NAV_TOMORROW: 1,
}
# Недельные вкладки: «Эта неделя» и «Следующая неделя».
WEEK_VIEWS = (SCHEDULE_NAV_THIS_WEEK, SCHEDULE_NAV_NEXT_WEEK)


async def _is_not_command(message: Message) -> bool:
    """Пропустить дальше только название предмета, а не команду и не меню."""
    text = (message.text or "").strip()
    if text in MAIN_MENU_BUTTONS:
        return False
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
    """Режим расписания из статуса группы (по умолчанию — одна неделя)."""
    return group.get("schedule_mode") or SCHEDULE_MODE_WEEKLY


def _group_week_parity(group: dict) -> str | None:
    """Чётность идущей недели из статуса группы (None в режиме одной недели)."""
    return group.get("current_week_parity")


def _has_group_schedule(group: dict) -> bool:
    return bool(group.get("has_group_schedule"))


def _has_personal_schedule(group: dict) -> bool:
    return bool(group.get("has_personal_schedule"))


def _manage_text(group: dict, scope: str) -> str:
    """Текст меню настройки области."""
    return format_schedule_manage_text(
        scope,
        schedule_mode=_group_schedule_mode(group),
        current_week_parity=_group_week_parity(group),
        has_group=_has_group_schedule(group),
        has_personal=_has_personal_schedule(group),
    )


def _manage_keyboard(group: dict, scope: str) -> InlineKeyboardMarkup:
    return schedule_manage_keyboard(
        scope,
        has_group=_has_group_schedule(group),
        has_personal=_has_personal_schedule(group),
        schedule_mode=_group_schedule_mode(group),
        is_owner=bool(group.get("is_owner")),
    )


async def _edit_message(
    callback: CallbackQuery,
    text: str,
    keyboard: InlineKeyboardMarkup | None,
) -> None:
    """Перерисовать сообщение, не падая на идентичном тексте."""
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise


VIEW_CONTEXT_KEY = "schedule_view_context"


def _default_scope(group: dict) -> str:
    """Область просмотра по умолчанию: общая, если она настроена."""
    return "group" if _has_group_schedule(group) else "personal"


def _scope_has_schedule(group: dict, scope: str) -> bool:
    if scope == "personal":
        return _has_personal_schedule(group)
    return _has_group_schedule(group)


async def _remember_view_context(
    state: FSMContext, view_mode: str, scope: str
) -> None:
    """Сохранить вкладку и область, чтобы «Назад» вернул тот же экран."""
    await state.update_data(
        **{VIEW_CONTEXT_KEY: {"view": view_mode, "scope": scope}}
    )


async def _clear_keep_view_context(state: FSMContext) -> None:
    """Сбросить ввод/черновик, не теряя вкладку и область расписания."""
    data = await state.get_data()
    context = data.get(VIEW_CONTEXT_KEY)
    await state.set_state(None)
    await state.set_data({})
    if isinstance(context, dict) and context.get("view"):
        await state.set_data({VIEW_CONTEXT_KEY: context})


async def _recall_view_context(state: FSMContext) -> tuple[str, str | None]:
    data = await state.get_data()
    context = data.get(VIEW_CONTEXT_KEY)
    if not isinstance(context, dict):
        return SCHEDULE_NAV_TODAY, None
    view_mode = normalize_schedule_view(context.get("view"))
    if view_mode not in VIEW_OFFSETS and view_mode not in WEEK_VIEWS:
        view_mode = SCHEDULE_NAV_TODAY
    scope = context.get("scope")
    return view_mode, scope if scope in SCOPES else None


async def _render_day_view(
    telegram_user_id: int,
    group: dict,
    view_mode: str,
    scope: str,
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать экран «Сегодня»/«Завтра»: пары выбранной области + ДЗ.

    None, если пользователь успел выйти из группы.
    """
    entries = await api_client.list_schedule(telegram_user_id, scope=scope)
    items = await api_client.list_homework(telegram_user_id, include_archived=False)
    if entries is None or items is None:
        return None

    target_date = date.today() + timedelta(days=VIEW_OFFSETS[view_mode])
    return format_schedule_day(
        entries,
        items,
        telegram_user_id,
        target_date=target_date,
        view_mode=view_mode,
        is_personal=scope == "personal",
        schedule_mode=_group_schedule_mode(group),
        current_week_parity=_group_week_parity(group),
    )


async def _render_week_view(
    telegram_user_id: int, group: dict, view_mode: str, scope: str
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать недельный просмотр выбранной недели: слоты + задания.

    Задания берём только актуальные (`include_archived=False`): архив нужен в
    `/list`, а в расписании он бы мешал. В форматтере они отбираются по дате
    срока внутри выбранной недели и крепятся под последней парой своего
    предмета в день срока; остальные уходят в блок «Вне пар».
    """
    entries = await api_client.list_schedule(telegram_user_id, scope=scope)
    items = await api_client.list_homework(telegram_user_id, include_archived=False)
    if entries is None or items is None:
        return None
    return format_schedule(
        entries,
        is_personal=scope == "personal",
        schedule_mode=_group_schedule_mode(group),
        current_week_parity=_group_week_parity(group),
        active=view_mode,
        homework_items=items,
        telegram_user_id=telegram_user_id,
    )


async def _render_view(
    telegram_user_id: int, group: dict, view_mode: str, scope: str
) -> tuple[str, InlineKeyboardMarkup] | None:
    if view_mode in WEEK_VIEWS:
        return await _render_week_view(telegram_user_id, group, view_mode, scope)
    return await _render_day_view(telegram_user_id, group, view_mode, scope)


async def _load_group(telegram_user_id: int) -> dict | None:
    """GET /groups/me с пробросом ошибок вызывающему хендлеру."""
    return await api_client.get_my_group(telegram_user_id)


async def _start_view(
    *,
    send: bool,
    target: Message | CallbackQuery,
    state: FSMContext,
    view_mode: str,
    scope: str | None = None,
) -> bool:
    """Общий вход в просмотр: и для команды, и для колбэка вкладки/области.

    `send=True` — отправить новое сообщение (команда `/schedule`), иначе
    отредактировать текущее. `scope=None` сохраняет область из контекста,
    а без контекста берёт общую, если она настроена.
    """
    context_view, context_scope = await _recall_view_context(state)
    await _clear_keep_view_context(state)
    if scope not in SCOPES:
        scope = context_scope
    view_mode = normalize_schedule_view(view_mode)
    if view_mode not in VIEW_OFFSETS and view_mode not in WEEK_VIEWS:
        view_mode = context_view
    user_id = target.from_user.id

    def _answer(text: str, keyboard: InlineKeyboardMarkup | None) -> None:
        if send:
            return target.answer(text, parse_mode="HTML", reply_markup=keyboard)
        return _edit_message(target, text, keyboard)

    try:
        group = await _load_group(user_id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        if send:
            await target.answer(_error_text(error))
        else:
            await target.answer(_error_text(error), show_alert=True)
        return False
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        if send:
            await target.answer(SERVICE_UNAVAILABLE_TEXT)
        else:
            await target.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return False

    if group is None:
        if send:
            await target.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        else:
            await target.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return False

    if scope not in SCOPES:
        scope = _default_scope(group)
    await _remember_view_context(state, view_mode, scope)

    if not _scope_has_schedule(group, scope):
        text, keyboard = format_schedule_empty(
            bool(group.get("is_owner")),
            view=view_mode,
            scope=scope,
            has_group=_has_group_schedule(group),
            has_personal=_has_personal_schedule(group),
        )
        await _answer(text, keyboard)
        return True

    try:
        rendered = await _render_view(user_id, group, view_mode, scope)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        if send:
            await target.answer(_error_text(error))
        else:
            await target.answer(_error_text(error), show_alert=True)
        return False
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        if send:
            await target.answer(SERVICE_UNAVAILABLE_TEXT)
        else:
            await target.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return False

    if rendered is None:
        if send:
            await target.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        else:
            await target.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return False

    await _answer(*rendered)
    return True


@router.message(Command("schedule"))
async def handle_schedule(message: Message, state: FSMContext) -> None:
    """Показать расписание на сегодня (или приглашение его завести)."""
    await _start_view(
        send=True,
        target=message,
        state=state,
        view_mode=SCHEDULE_NAV_TODAY,
    )


@router.callback_query(F.data.startswith("sched_view:"))
async def handle_view(callback: CallbackQuery, state: FSMContext) -> None:
    """Переключить вкладку просмотра: Сегодня / Завтра / Эта / Следующая."""
    # Старый callback `sched_view:week` — алиас «Эта неделя».
    view_mode = normalize_schedule_view(callback.data.split(":", 1)[1])
    if view_mode not in (
        SCHEDULE_NAV_TODAY,
        SCHEDULE_NAV_TOMORROW,
        SCHEDULE_NAV_THIS_WEEK,
        SCHEDULE_NAV_NEXT_WEEK,
    ):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await _start_view(
        send=False,
        target=callback,
        state=state,
        view_mode=view_mode,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_scope:"))
async def handle_view_scope(callback: CallbackQuery, state: FSMContext) -> None:
    """Переключить область просмотра: `👥 Общее` / `👤 Личное`."""
    parts = (callback.data or "").split(":")
    scope = parts[1] if len(parts) > 1 else ""
    if scope not in SCOPES:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    context_view, _ = await _recall_view_context(state)
    view_mode = normalize_schedule_view(parts[2] if len(parts) > 2 else "")
    if view_mode not in VIEW_OFFSETS and view_mode not in WEEK_VIEWS:
        view_mode = context_view

    await _start_view(
        send=False,
        target=callback,
        state=state,
        view_mode=view_mode,
        scope=scope,
    )
    await callback.answer()


@router.callback_query(F.data == SCHEDULE_BACK_CALLBACK)
async def handle_back(callback: CallbackQuery, state: FSMContext) -> None:
    """«Назад» из `schedule.manage` — на ту же вкладку и область просмотра."""
    view_mode, scope = await _recall_view_context(state)
    await _start_view(
        send=False,
        target=callback,
        state=state,
        view_mode=view_mode,
        scope=scope,
    )
    await callback.answer()


# --- меню настройки ---


@router.callback_query(F.data == "sched_cfg")
async def handle_settings(callback: CallbackQuery, state: FSMContext) -> None:
    """Открыть настройку: владельцу — выбор области, участнику — личное меню."""
    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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

    if group.get("is_owner"):
        await _edit_message(
            callback,
            CFG_TITLE_TEXT,
            schedule_scope_choice_keyboard(
                _has_group_schedule(group),
                _has_personal_schedule(group),
                is_owner=True,
            ),
        )
    else:
        # Участнику общее расписание недоступно: сразу его личное меню.
        await _edit_message(
            callback, _manage_text(group, "personal"), _manage_keyboard(group, "personal")
        )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_cfg:"))
async def handle_settings_scope(callback: CallbackQuery, state: FSMContext) -> None:
    """Открыть меню настройки выбранной области."""
    scope = callback.data.split(":", 1)[1]
    if scope not in SCOPES:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        # Кнопки у участника быть не должно, но нажатие могло остаться в
        # истории чата — проверяем и здесь, а не только на бэкенде.
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    await _edit_message(callback, _manage_text(group, scope), _manage_keyboard(group, scope))
    await callback.answer()


async def _render_manage(
    callback: CallbackQuery,
    scope: str,
    *,
    toast: str | None = None,
    show_alert: bool = False,
) -> None:
    """Перечитать статус группы и перерисовать меню настройки области.

    `toast=None` — просто вернуться в manage (например, «Отмена»).
    Ошибка чтения статуса не оставляет пользователя на промежуточном экране:
    показываем её алертом.
    """
    try:
        group = await _load_group(callback.from_user.id)
    except (ApiError, httpx.ConnectError, httpx.TimeoutException) as error:
        if isinstance(error, ApiError):
            _log_api_error(error, "get_my_group")
            text = _error_text(error)
        else:
            logger.warning("Backend unavailable on get_my_group: %s", error)
            text = SERVICE_UNAVAILABLE_TEXT
        await callback.answer(text, show_alert=True)
        return
    if group is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return
    if toast is None:
        await callback.answer()
    else:
        await callback.answer(toast, show_alert=show_alert)
    await _edit_message(callback, _manage_text(group, scope), _manage_keyboard(group, scope))


async def _refresh_manage(
    callback: CallbackQuery, scope: str, toast: str
) -> None:
    await _render_manage(callback, scope, toast=toast)


@router.callback_query(F.data == "sched_copy")
async def handle_copy_personal(callback: CallbackQuery, state: FSMContext) -> None:
    """Скопировать общее расписание группы в личное."""
    await _clear_keep_view_context(state)
    try:
        await api_client.copy_personal_schedule(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "copy_personal_schedule")
        if error.status_code == 400:
            await callback.answer(GROUP_SCHEDULE_EMPTY_TEXT, show_alert=True)
        elif error.status_code == 404:
            await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on copy_personal_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _refresh_manage(callback, "personal", COPY_DONE_TEXT)


@router.callback_query(F.data == "sched_clear")
async def handle_clear_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Сброс личного расписания: сначала modal confirm, без потери данных."""
    await _clear_keep_view_context(state)
    await _edit_message(
        callback,
        SCHEDULE_CLEAR_CONFIRM_TEXT,
        schedule_clear_confirm_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "sched_clear_cancel")
async def handle_clear_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """«❌ Отмена» в подтверждении сброса — назад в manage без изменений."""
    await _clear_keep_view_context(state)
    await _render_manage(callback, "personal")


@router.callback_query(F.data == "sched_clear_ok")
async def handle_clear_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Подтверждённый сброс личного расписания: снова действует общее."""
    await _clear_keep_view_context(state)
    try:
        await api_client.clear_personal_schedule(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "clear_personal_schedule")
        if error.status_code == 404:
            await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on clear_personal_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _refresh_manage(callback, "personal", CLEAR_DONE_TEXT)


# --- правка пар по дням ---


@router.callback_query(F.data.startswith("sched_edit:"))
async def handle_edit_scope(callback: CallbackQuery, state: FSMContext) -> None:
    """Выбор дня недели для правки пар выбранной области."""
    scope = callback.data.split(":", 1)[1]
    if scope not in SCOPES:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    await _edit_message(
        callback, WEEKDAY_PROMPT_TEXT, schedule_edit_weekdays_keyboard(scope)
    )
    await callback.answer()


async def _show_day_edit_screen(
    callback: CallbackQuery, state: FSMContext, scope: str, weekday: int
) -> None:
    """Перечитать область и показать экран правки дня."""
    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    try:
        entries = await api_client.list_schedule(callback.from_user.id, scope=scope)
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

    text, keyboard = format_schedule_day_edit(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_group_schedule_mode(group),
    )
    await _edit_message(callback, text, keyboard)
    await callback.answer()


def _parse_day_callback(data: str) -> tuple[str, int] | None:
    """Разобрать `<prefix>:<scope>:<weekday>`; None — битые данные."""
    parts = data.split(":")
    if len(parts) != 3:
        return None
    _, scope, raw_weekday = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        return None
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        return None
    return scope, weekday


@router.callback_query(F.data.startswith("sched_eday:"))
async def handle_edit_day(callback: CallbackQuery, state: FSMContext) -> None:
    """Показать экран правки выбранного дня."""
    parsed = _parse_day_callback(callback.data)
    if parsed is None:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    scope, weekday = parsed
    await _show_day_edit_screen(callback, state, scope, weekday)


@router.callback_query(F.data.startswith("sched_del_cancel:"))
async def handle_delete_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """«❌ Отмена» в подтверждении удаления пары — назад в тот же день."""
    parsed = _parse_day_callback(callback.data)
    if parsed is None:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    scope, weekday = parsed
    await _show_day_edit_screen(callback, state, scope, weekday)


@router.callback_query(F.data.startswith("sched_del:"))
async def handle_delete_entry(callback: CallbackQuery, state: FSMContext) -> None:
    """Показать подтверждение удаления пары в том же экране дня."""
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_entry_id, raw_weekday = parts
    try:
        entry_id = int(raw_entry_id)
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
        entries = await api_client.list_schedule(callback.from_user.id, scope=scope)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if group is None or entries is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    entry = next(
        (item for item in entries if int(item.get("id") or 0) == entry_id), None
    )
    if entry is None:
        await callback.answer(ENTRY_NOT_FOUND_TEXT, show_alert=True)
        return

    text, _, _, _ = format_schedule_day_edit_view(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_group_schedule_mode(group),
    )
    await _edit_message(
        callback,
        format_schedule_delete_confirm(
            text, subject=str(entry.get("subject") or "")
        ),
        schedule_delete_confirm_keyboard(scope, entry_id, weekday),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_del_ok:"))
async def handle_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Подтверждённое удаление пары и перерисовка того же дня."""
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_entry_id, raw_weekday = parts
    try:
        entry_id = int(raw_entry_id)
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await _clear_keep_view_context(state)
    try:
        await api_client.delete_schedule_entry(
            callback.from_user.id, entry_id, scope=scope
        )
    except ApiError as error:
        _log_api_error(error, "delete_schedule_entry")
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        elif error.status_code == 404:
            await callback.answer(ENTRY_NOT_FOUND_TEXT, show_alert=True)
        else:
            await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on delete_schedule_entry: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    try:
        group = await _load_group(callback.from_user.id)
        entries = await api_client.list_schedule(callback.from_user.id, scope=scope)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(ENTRY_DELETED_TEXT)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(ENTRY_DELETED_TEXT)
        return

    if group is None or entries is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    text, keyboard = format_schedule_day_edit(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_group_schedule_mode(group),
    )
    await _edit_message(callback, text, keyboard)
    await callback.answer(ENTRY_DELETED_TEXT)


async def _render_day_by_ids(
    callback: CallbackQuery, scope: str, weekday: int
) -> None:
    """Перечитать и перерисовать экран дня; ошибку показать алертом."""
    try:
        group = await _load_group(callback.from_user.id)
        entries = await api_client.list_schedule(callback.from_user.id, scope=scope)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return
    if group is None or entries is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    text, keyboard = format_schedule_day_edit(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_group_schedule_mode(group),
    )
    await _edit_message(callback, text, keyboard)


@router.callback_query(F.data == "sched_add:cancel")
async def handle_add_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить ввод пары/заполнение дня и вернуться на тот же экран дня."""
    # Старая клавиатура выбора чётности тоже вела сюда: из неё «Отмена»
    # возвращает в manage общего расписания, а не в пустой экран.
    if await state.get_state() == ScheduleStates.waiting_for_parity.state:
        await _clear_keep_view_context(state)
        await _render_manage(callback, "group")
        return
    data = await state.get_data()
    scope = data.get("scope")
    weekday = data.get("weekday")
    await _clear_keep_view_context(state)
    if scope in SCOPES and isinstance(weekday, int):
        await _render_day_by_ids(callback, scope, weekday)
        await callback.answer()
        return
    await callback.message.edit_text(ADD_CANCELLED_TEXT, reply_markup=empty_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("sched_add:"))
async def handle_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Начать добавление ОДНОЙ пары в конкретный день области."""
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_weekday = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    schedule_mode = _group_schedule_mode(group)
    await state.update_data(
        scope=scope,
        weekday=weekday,
        schedule_mode=schedule_mode,
        add_mode="single",
        week_type=WEEK_TYPE_EVERY,
    )
    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        # В двух недельном режиме сначала явно выбираем чётность пары.
        await state.set_state(ScheduleStates.waiting_for_week_type)
        await callback.message.edit_text(
            WEEK_TYPE_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
            reply_markup=schedule_week_type_keyboard(scope, weekday),
        )
        await callback.answer()
        return

    await state.set_state(ScheduleStates.waiting_for_subject)
    await callback.message.edit_text(
        SUBJECT_PROMPT_SINGLE_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
        reply_markup=schedule_cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_fill:"))
async def handle_fill_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Заполнить день списком пар через LLM: ввод → предпросмотр → запись."""
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_weekday = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    schedule_mode = _group_schedule_mode(group)
    await state.update_data(
        scope=scope,
        weekday=weekday,
        schedule_mode=schedule_mode,
        add_mode="fill",
        week_type=None,
    )
    prompt = (
        SCHEDULE_DAY_FILL_PROMPT_BIWEEKLY
        if schedule_mode == SCHEDULE_MODE_BIWEEKLY
        else SCHEDULE_DAY_FILL_PROMPT_WEEKLY
    ).format(day=WEEKDAY_NAMES[weekday])
    await state.set_state(ScheduleStates.waiting_for_subject)
    await callback.message.edit_text(prompt, reply_markup=schedule_cancel_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("sched_wtype:"))
async def handle_week_type_chosen(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Запомнить тип недели и попросить название предмета текстом."""
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_weekday, week_type = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if (
        scope not in SCOPES
        or not 0 <= weekday < len(WEEKDAY_NAMES)
        or week_type not in WEEK_TYPE_LABELS
    ):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    await state.update_data(scope=scope, weekday=weekday, week_type=week_type, add_mode="single")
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
    StateFilter(ScheduleStates.waiting_for_week_type),
    F.text,
    _is_not_command,
)
async def handle_week_type_step_text(message: Message, state: FSMContext) -> None:
    """Текст на шаге выбора типа недели: напомнить про кнопки."""
    data = await state.get_data()
    scope = data.get("scope")
    weekday = data.get("weekday")
    if scope not in SCOPES or not isinstance(weekday, int):
        await _clear_keep_view_context(state)
        await message.answer(MISSING_WEEKDAY_TEXT)
        return

    await message.answer(
        WEEK_TYPE_PROMPT_TEMPLATE.format(day=WEEKDAY_NAMES[weekday]),
        reply_markup=schedule_week_type_keyboard(scope, weekday),
    )


async def _render_day_edit(
    telegram_user_id: int, scope: str, weekday: int
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Перечитать область и собрать экран правки дня; None — нет группы."""
    group = await _load_group(telegram_user_id)
    if group is None:
        return None
    entries = await api_client.list_schedule(telegram_user_id, scope=scope)
    if entries is None:
        return None
    return format_schedule_day_edit(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_group_schedule_mode(group),
    )


# Маркеры чётности в тексте: если они есть, это уже список пар, а не одно
# название предмета — ручной fallback при недоступном LLM такому тексту не
# поможет (чётность нужно разобрать).
PARITY_TEXT_MARKERS = (
    "чёт",
    "чет",
    "нечёт",
    "нечет",
    "числ",
    "знам",
)


def _looks_like_single_subject(text: str) -> bool:
    """Похоже ли сообщение на одно простое название предмета (Шаг 19).

    Проверка для graceful fallback: если LLM недоступна, но пользователь
    вводит «Физика», пару можно сохранить напрямую (`week_type=every`).
    Одна строка без `,`/`;` и без пометок чётности — безопасный случай.
    """
    stripped = (text or "").strip()
    if not stripped or "\n" in stripped:
        return False
    if "," in stripped or ";" in stripped:
        return False
    lowered = stripped.casefold()
    return not any(marker in lowered for marker in PARITY_TEXT_MARKERS)


async def _finish_day_fill(
    message: Message,
    scope: str,
    weekday: int,
    count: int,
    *,
    confirmation: str | None = None,
) -> None:
    """Подтвердить добавление и перерисовать экран того же дня.

    Если перечитать день не удалось, пользователь всё равно узнает, что пары
    сохранены: подтверждение важнее картинки.
    """
    confirmation = confirmation or SCHEDULE_DAY_FILL_ADDED_TEMPLATE.format(
        count=count
    )
    try:
        rendered = await _render_day_edit(message.from_user.id, scope, weekday)
    except ApiError as error:
        _log_api_error(error, "list_schedule")
        await message.answer(confirmation)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_schedule: %s", error)
        await message.answer(confirmation)
        return

    if rendered is None:
        await message.answer(confirmation)
        return

    text_out, keyboard = rendered
    await message.answer(
        f"{confirmation}\n\n{text_out}",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def _fallback_single_subject(
    message: Message,
    state: FSMContext,
    scope: str,
    weekday: int,
    text: str,
) -> None:
    """Сохранить одну пару без LLM, если сервис распознавания недоступен.

    Работает только для явно одиночного названия предмета: список пар без
    разбора сохранить нельзя (неизвестно, где чей предмет и чётность).
    """
    if not _looks_like_single_subject(text):
        # Состояние оставляем: пользователь может повторить ввод позже.
        await message.answer(SCHEDULE_IMPORT_UNAVAILABLE_TEXT)
        return

    try:
        await api_client.add_schedule_entry(
            message.from_user.id,
            weekday,
            text,
            week_type=WEEK_TYPE_EVERY,
            scope=scope,
        )
    except ApiError as error:
        _log_api_error(error, "add_schedule_entry")
        if error.status_code == 400:
            await message.answer(SUBJECT_EMPTY_TEXT)
            return
        await _clear_keep_view_context(state)
        if error.status_code == 403:
            await message.answer(OWNER_ONLY_TEXT)
        else:
            await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on add_schedule_entry: %s", error)
        await _clear_keep_view_context(state)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    await _clear_keep_view_context(state)
    await _finish_day_fill(message, scope, weekday, count=1)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_subject),
    F.text,
    _is_not_command,
)
async def handle_subject_text(message: Message, state: FSMContext) -> None:
    """Название одной пары или список пар для заполнения дня.

    Режим хранится в FSM: `single` — сохранить одну пару (`week_type` уже
    выбран), `fill` — отдать список в LLM, показать предпросмотр и писать
    только после подтверждения.
    """
    text = (message.text or "").strip()
    data = await state.get_data()
    scope = data.get("scope")
    weekday = data.get("weekday")
    if scope not in SCOPES:
        await _clear_keep_view_context(state)
        await message.answer(MISSING_SCOPE_TEXT)
        return
    if not isinstance(weekday, int):
        await _clear_keep_view_context(state)
        await message.answer(MISSING_WEEKDAY_TEXT)
        return

    if data.get("add_mode") != "fill":
        if not text:
            await message.answer(SUBJECT_EMPTY_TEXT)
            return
        week_type = data.get("week_type") or WEEK_TYPE_EVERY
        try:
            await api_client.add_schedule_entry(
                message.from_user.id,
                weekday,
                text,
                week_type=week_type,
                scope=scope,
            )
        except ApiError as error:
            _log_api_error(error, "add_schedule_entry")
            if error.status_code == 400:
                await message.answer(SUBJECT_EMPTY_TEXT)
                return
            if error.status_code == 403:
                await _clear_keep_view_context(state)
                await message.answer(OWNER_ONLY_TEXT)
                return
            if error.status_code == 404:
                await _clear_keep_view_context(state)
                await message.answer(
                    NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard()
                )
                return
            # 5xx/сеть: состояние и день сохраняем — ввод можно повторить.
            await message.answer(_error_text(error))
            return
        except (httpx.ConnectError, httpx.TimeoutException) as error:
            logger.warning("Backend unavailable on add_schedule_entry: %s", error)
            await message.answer(SERVICE_UNAVAILABLE_TEXT)
            return

        await _clear_keep_view_context(state)
        await _finish_day_fill(
            message,
            scope,
            weekday,
            count=1,
            confirmation=SCHEDULE_DAY_ADDED_TEXT,
        )
        return

    if not text:
        # Состояние не сбрасываем: пусть повторит ввод.
        await message.answer(SUBJECT_EMPTY_TEXT)
        return

    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        draft = await api_client.draft_schedule(
            message.from_user.id,
            scope=scope,
            raw_text=text,
            fixed_weekday=weekday,
        )
    except ApiError as error:
        if error.status_code in (502, 503):
            # Распознавание недоступно — одиночный предмет можно сохранить
            # напрямую, список пар без LLM не разобрать.
            _log_api_error(error, "draft_schedule")
            await _fallback_single_subject(message, state, scope, weekday, text)
            return
        if error.status_code == 400:
            # Источник не разобрался (пустой/битый текст): остаёмся в состоянии.
            await message.answer(SCHEDULE_DAY_FILL_EMPTY_TEXT)
            return
        _log_api_error(error, "draft_schedule")
        await _clear_keep_view_context(state)
        if error.status_code == 403:
            await message.answer(OWNER_ONLY_TEXT)
        elif error.status_code == 404:
            await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        else:
            await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on draft_schedule: %s", error)
        await _fallback_single_subject(message, state, scope, weekday, text)
        return

    slots = _normalize_draft_slots(draft)
    if not slots:
        # Ничего не распознано — остаёмся в waiting_for_subject.
        await message.answer(SCHEDULE_DAY_FILL_EMPTY_TEXT)
        return

    await state.update_data(fill_slots=slots, week_type=None, add_mode="fill")
    preview = format_schedule_day_fill_preview(
        slots,
        weekday=weekday,
        scope=scope,
        schedule_mode=data.get("schedule_mode") or SCHEDULE_MODE_WEEKLY,
    )
    await message.answer(
        preview,
        parse_mode="HTML",
        reply_markup=schedule_day_fill_preview_keyboard(scope, weekday),
    )


@router.callback_query(F.data.startswith("sched_fill_ok:"))
async def handle_fill_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """Записать предпросмотр пар и вернуть пользователя на тот же день."""
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_weekday = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    data = await state.get_data()
    slots = data.get("fill_slots")
    if not isinstance(slots, list) or not slots:
        await callback.answer(SCHEDULE_DAY_FILL_EMPTY_TEXT, show_alert=True)
        return

    try:
        await api_client.bulk_save_schedule(
            callback.from_user.id,
            slots,
            scope=scope,
            replace=False,
        )
    except ApiError as error:
        _log_api_error(error, "bulk_save_schedule")
        if error.status_code == 403:
            await _clear_keep_view_context(state)
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        if error.status_code == 404:
            await _clear_keep_view_context(state)
            await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
            return
        # Предпросмотр и состояние сохраняем: сохранение можно повторить.
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on bulk_save_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    count = len(slots)
    await _clear_keep_view_context(state)
    await callback.answer(SCHEDULE_DAY_FILL_ADDED_TEMPLATE.format(count=count))
    await _render_day_by_ids(callback, scope, weekday)


@router.callback_query(F.data.startswith("sched_fill_cancel:"))
async def handle_fill_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить предпросмотр заполнения и вернуться на тот же день."""
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, scope, raw_weekday = parts
    try:
        weekday = int(raw_weekday)
    except ValueError:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    if scope not in SCOPES or not 0 <= weekday < len(WEEKDAY_NAMES):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    await _clear_keep_view_context(state)
    await callback.answer()
    await _render_day_by_ids(callback, scope, weekday)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_subject),
    ~F.text,
)
async def handle_subject_media(message: Message, state: FSMContext) -> None:
    """Медиа вместо названия предмета: просим текст, состояние сохраняем."""
    data = await state.get_data()
    scope = data.get("scope")
    weekday = data.get("weekday")
    markup = (
        schedule_cancel_keyboard()
        if scope in SCOPES and isinstance(weekday, int)
        else None
    )
    await message.answer(TEXT_EXPECTED_HINT, reply_markup=markup)


# --- режим расписания (только владелец) ---


@router.callback_query(F.data == "sched_mode")
async def handle_mode_open(callback: CallbackQuery, state: FSMContext) -> None:
    """«🔄 Режим/чётность» — единственный вход в смену режима недели."""
    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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

    text = format_schedule_mode_menu(
        _group_schedule_mode(group), _group_week_parity(group)
    )
    await _edit_message(callback, text, schedule_mode_keyboard())
    await callback.answer()


@router.callback_query(F.data == "sched_mode_cancel")
async def handle_mode_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """«❌ Отмена» в выборе режима — назад в manage без изменений."""
    await _clear_keep_view_context(state)
    await _render_manage(callback, "group")


@router.callback_query(F.data == "sched_mode:biweekly")
async def handle_mode_biweekly(callback: CallbackQuery, state: FSMContext) -> None:
    """Включить «две недели»: сначала спрашиваем, какая неделя идёт сейчас."""
    try:
        group = await _load_group(callback.from_user.id)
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
    await _edit_message(
        callback,
        format_schedule_parity_prompt(_group_week_parity(group)),
        schedule_parity_keyboard(),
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
        format_schedule_parity_prompt(None),
        reply_markup=schedule_parity_keyboard(),
    )


async def _render_group_manage(
    callback: CallbackQuery, toast: str, *, show_alert: bool = False
) -> None:
    """Показать меню настройки общего расписания после смены режима."""
    await _render_manage(
        callback, "group", toast=toast, show_alert=show_alert
    )


@router.callback_query(F.data == "sched_parity_cancel")
async def handle_parity_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """«❌ Отмена» в выборе чётности — назад в manage без смены режима."""
    await _clear_keep_view_context(state)
    await _render_manage(callback, "group")


@router.callback_query(F.data.startswith("sched_parity:"))
async def handle_parity_chosen(callback: CallbackQuery, state: FSMContext) -> None:
    """Включить «две недели» с выбранной чётностью текущей недели."""
    parity = callback.data.split(":", 1)[1]
    if parity not in (PARITY_ODD, PARITY_EVEN):
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        await api_client.set_schedule_mode(
            callback.from_user.id,
            SCHEDULE_MODE_BIWEEKLY,
            current_week_parity=parity,
        )
    except ApiError as error:
        _log_api_error(error, "set_schedule_mode")
        await _clear_keep_view_context(state)
        text = OWNER_ONLY_TEXT if error.status_code == 403 else _error_text(error)
        await _render_group_manage(callback, text, show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_schedule_mode: %s", error)
        await _clear_keep_view_context(state)
        await _render_group_manage(
            callback, SERVICE_UNAVAILABLE_TEXT, show_alert=True
        )
        return

    await _clear_keep_view_context(state)
    await _render_group_manage(callback, MODE_UPDATED_TEXT)


@router.callback_query(F.data == "sched_mode:weekly")
async def handle_mode_weekly(callback: CallbackQuery, state: FSMContext) -> None:
    """Вернуть режим одной недели.

    Слоты `odd`/`even` при этом не удаляются, поэтому в manage честно
    написано, что они снова станут видны при возврате в две недели.
    """
    try:
        await api_client.set_schedule_mode(
            callback.from_user.id, SCHEDULE_MODE_WEEKLY
        )
    except ApiError as error:
        _log_api_error(error, "set_schedule_mode")
        await _clear_keep_view_context(state)
        text = OWNER_ONLY_TEXT if error.status_code == 403 else _error_text(error)
        await _render_group_manage(callback, text, show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_schedule_mode: %s", error)
        await _clear_keep_view_context(state)
        await _render_group_manage(
            callback, SERVICE_UNAVAILABLE_TEXT, show_alert=True
        )
        return

    # Незавершённый выбор чётности больше не актуален: режим уже переключён.
    await _clear_keep_view_context(state)
    await _render_group_manage(callback, WEEKLY_MODE_TEXT)


# --- импорт расписания (Шаг 14.3б) ---


async def _download_file_bytes(bot, file_id: str) -> bytes:
    """Скачать файл из Telegram в память.

    Отдельная функция — единственная точка скачивания в этом сценарии: тесты
    подменяют её, поэтому ни один тест не ходит в сеть Telegram.
    """
    buffer = io.BytesIO()
    await bot.download(file_id, destination=buffer)
    return buffer.getvalue()


def _filename_extension(filename: str | None) -> str:
    """Расширение файла в нижнем регистре ('.pdf', '.xlsx') или пусто."""
    name = (filename or "").strip().lower()
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[1]


def _is_xls_format_error(detail: str | None) -> bool:
    """Бэкенд объяснил, что дело в старом формате .xls."""
    return ".xls" in (detail or "").lower()


# Детали пары из Шага 22.1: бот их не показывает в чате, но сохраняет.
SLOT_DETAIL_FIELDS = ("lesson_number", "lesson_time", "room", "teacher")


def _normalize_draft_slots(draft: dict) -> list[dict]:
    """Слоты черновика для сохранения: день/предмет/тип недели + детали пары.

    Номер пары, время, аудитория и преподаватель в тексте бота не выводятся
    (чтобы не перегружать чат), но при подтверждении импорта ОБЯЗАНЫ уйти в
    `POST /schedule/bulk`: иначе распознанные данные потеряются для Mini App.
    """
    slots: list[dict] = []
    for slot in draft.get("slots") or []:
        payload = {
            "weekday": slot.get("weekday"),
            "subject": slot.get("subject"),
            "week_type": slot.get("week_type") or WEEK_TYPE_EVERY,
        }
        for field in SLOT_DETAIL_FIELDS:
            value = slot.get(field)
            if value not in (None, ""):
                payload[field] = value
        slots.append(payload)
    return slots


async def _current_import_scope(message: Message, state: FSMContext) -> str | None:
    """Область импорта из FSM; без неё просим открыть настройку заново."""
    data = await state.get_data()
    scope = data.get("import_scope")
    if scope not in SCOPES:
        await _clear_keep_view_context(state)
        await message.answer(MISSING_SCOPE_TEXT)
        return None
    return scope


def _import_scope_label(scope: str) -> str:
    """Каноническая подпись области импорта (раздел 6.2)."""
    return (
        SCHEDULE_SCOPE_PERSONAL_LABEL
        if scope == "personal"
        else SCHEDULE_SCOPE_GROUP_LABEL
    )


def _import_prompt_text(scope: str) -> str:
    """Текст экрана ввода импорта с явно выбранной областью."""
    return SCHEDULE_IMPORT_PROMPT_TEMPLATE.format(
        scope=_import_scope_label(scope)
    )


async def _import_input_markup(
    state: FSMContext, scope: str
) -> InlineKeyboardMarkup:
    """Клавиатура ввода импорта: смена области и отмена."""
    data = await state.get_data()
    return schedule_import_input_keyboard(
        scope, is_owner=bool(data.get("import_is_owner"))
    )


async def _parse_import_source(
    message: Message,
    state: FSMContext,
    scope: str,
    source: dict,
) -> None:
    """Отправить источник в черновик импорта и показать предпросмотр.

    Состояние сбрасывается только когда продолжать бессмысленно: нет прав,
    недоступен сервис распознавания. Ошибки формата (400) и размера (413)
    оставляют `waiting_for_import` — пользователь просто пришлёт другой файл.

    Предпросмотр отправляется ДО записи `confirming_import`: его id отличает
    кнопки актуального предпросмотра от кнопок предыдущего (как в Шаге 9.4).
    """
    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        draft = await api_client.draft_schedule(
            message.from_user.id, scope, **source
        )
    except ApiError as error:
        if error.status_code == 400:
            # Причина 400 важна пользователю: битый файл и старый .xls —
            # разные советы, поэтому подсказку про .xls берём из detail.
            text = (
                SCHEDULE_XLS_FORMAT_TEXT
                if _is_xls_format_error(error.detail)
                else SCHEDULE_IMPORT_PARSE_ERROR_TEXT
            )
            logger.warning(
                "Schedule draft rejected with 400: filename=%r detail=%s",
                source.get("filename"),
                error.detail,
            )
            await message.answer(
                text, reply_markup=await _import_input_markup(state, scope)
            )
            return
        if error.status_code == 413:
            await message.answer(
                SCHEDULE_FILE_TOO_LARGE_TEXT,
                reply_markup=await _import_input_markup(state, scope),
            )
            return
        if error.status_code == 403:
            await _clear_keep_view_context(state)
            await message.answer(OWNER_ONLY_TEXT)
            return
        if error.status_code == 404:
            await _clear_keep_view_context(state)
            await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
            return
        _log_api_error(error, "draft_schedule")
        await _clear_keep_view_context(state)
        await message.answer(SCHEDULE_IMPORT_UNAVAILABLE_TEXT)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on draft_schedule: %s", error)
        await _clear_keep_view_context(state)
        await message.answer(SCHEDULE_IMPORT_UNAVAILABLE_TEXT)
        return

    slots = _normalize_draft_slots(draft)
    if not slots:
        # Ничего не распознано — остаёмся в ожидании другого ввода.
        await message.answer(
            SCHEDULE_IMPORT_EMPTY_TEXT,
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    # Актуальный набор кнопок зависит от того, есть ли уже пары в области:
    # «Дополнить/Заменить» или одно «Сохранить».
    try:
        group = await _load_group(message.from_user.id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if group is None:
        await _clear_keep_view_context(state)
        await message.answer(NOT_IN_GROUP_TEXT, reply_markup=onboarding_keyboard())
        return

    has_existing = (
        _has_personal_schedule(group)
        if scope == "personal"
        else _has_group_schedule(group)
    )
    text, keyboard = format_schedule_draft(
        draft, scope=scope, has_existing=has_existing
    )
    sent = await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    await state.set_state(ScheduleStates.confirming_import)
    await state.update_data(
        import_scope=scope,
        import_slots=slots,
        import_draft=draft,
        import_has_existing=has_existing,
        import_draft_message_id=sent.message_id,
    )


@router.callback_query(F.data.startswith("sched_imp:start:"))
async def handle_import_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Начать импорт расписания в выбранную область."""
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[2] not in SCOPES:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    scope = parts[2]

    # Незавершённый альбом из предыдущей попытки больше не нужен: иначе его
    # таймер прислал бы предпросмотр поверх нового импорта.
    _reset_album_buffers()
    await _clear_keep_view_context(state)
    try:
        group = await _load_group(callback.from_user.id)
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
    if scope == "group" and not group.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    await state.set_state(ScheduleStates.waiting_for_import)
    await state.update_data(
        import_scope=scope,
        import_is_owner=bool(group.get("is_owner")),
    )
    await _edit_message(
        callback,
        _import_prompt_text(scope),
        schedule_import_input_keyboard(
            scope, is_owner=bool(group.get("is_owner"))
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("sched_imp:scope:"))
async def handle_import_scope(callback: CallbackQuery, state: FSMContext) -> None:
    """Сменить область на экране ввода: незавершённый ввод сбрасывается."""
    scope = callback.data.split(":", 2)[2]
    if scope not in SCOPES:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    if await state.get_state() != ScheduleStates.waiting_for_import.state:
        # На этапе предпросмотра область уже зафиксирована.
        await callback.answer(SCHEDULE_IMPORT_SCOPE_LOCKED_TEXT, show_alert=True)
        return

    try:
        group = await _load_group(callback.from_user.id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if group is None:
        await _clear_keep_view_context(state)
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    is_owner = bool(group.get("is_owner"))
    if scope == "group" and not is_owner:
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    # Смена области отбрасывает незавершённый альбом и накопленные данные.
    _reset_album_buffers()
    await state.update_data(
        import_scope=scope,
        import_is_owner=is_owner,
        import_slots=None,
        import_draft=None,
        import_has_existing=None,
        import_draft_message_id=None,
    )
    await _edit_message(
        callback,
        _import_prompt_text(scope),
        schedule_import_input_keyboard(scope, is_owner=is_owner),
    )
    await callback.answer()


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_import),
    F.text,
    _is_not_command,
)
async def handle_import_text(message: Message, state: FSMContext) -> None:
    """Импорт из текста: список пар в свободной форме."""
    scope = await _current_import_scope(message, state)
    if scope is None:
        return

    text = (message.text or "").strip()
    if not text:
        await message.answer(
            _import_prompt_text(scope),
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    await _parse_import_source(message, state, scope, {"raw_text": text})


# Незавершённые альбомы: (chat_id, user_id, media_group_id) → части.
# Хранилище лёгкое и живёт только до срабатывания таймера: файлы качаются
# уже после того, как пришли все части одного альбома.
_ALBUM_BUFFERS: dict[tuple[int, int, str], dict] = {}


def _album_key(message: Message) -> tuple[int, int, str]:
    """Ключ альбома: один и тот же для всех его частей."""
    return (
        message.chat.id,
        message.from_user.id,
        str(message.media_group_id),
    )


def _reset_album_buffers() -> None:
    """Отменить незавершённые альбомы (повторный старт импорта, тесты)."""
    for buffer in list(_ALBUM_BUFFERS.values()):
        task = buffer.get("task")
        if task is not None and not task.done():
            task.cancel()
    _ALBUM_BUFFERS.clear()


def _file_candidate(message: Message, *, index: int | None = None) -> dict | None:
    """Файл сообщения как кандидат импорта; None — формат не поддерживается.

    `index` задаёт имя фото внутри альбома (`schedule_2.jpg`): Telegram не
    присылает имён у фото, а бэкенду полезно видеть разные источники.
    """
    if message.photo:
        photo = message.photo[-1]
        return {
            "file_id": photo.file_id,
            "filename": "schedule.jpg" if index is None else f"schedule_{index}.jpg",
            "mime_type": "image/jpeg",
            "file_size": getattr(photo, "file_size", None),
        }

    document = message.document
    if document is None:
        return None
    filename = (document.file_name or "").strip()
    extension = _filename_extension(filename)
    if extension not in SUPPORTED_SCHEDULE_EXTENSIONS:
        return None
    mime_type = (
        (document.mime_type or "").strip().lower()
        or SCHEDULE_DOCUMENT_MIME_TYPES[extension]
    )
    if not filename:
        filename = f"schedule{extension}"
    return {
        "file_id": document.file_id,
        "filename": filename,
        "mime_type": mime_type,
        "file_size": getattr(document, "file_size", None),
    }


async def _collect_album_part(message: Message, state: FSMContext, scope: str) -> None:
    """Добавить часть альбома в буфер и запустить таймер (один на альбом)."""
    key = _album_key(message)
    buffer = _ALBUM_BUFFERS.get(key)
    if buffer is None:
        buffer = {"parts": [], "caption": None, "task": None}
        _ALBUM_BUFFERS[key] = buffer
        buffer["task"] = asyncio.create_task(
            _flush_album_after_delay(key, message, state, scope)
        )
    buffer["parts"].append(message)
    caption = (message.caption or "").strip()
    if caption and not buffer["caption"]:
        buffer["caption"] = caption


async def _flush_album_after_delay(
    key: tuple[int, int, str],
    message: Message,
    state: FSMContext,
    scope: str,
) -> None:
    """Дождаться остальных частей альбома и разобрать его одним запросом."""
    try:
        await asyncio.sleep(ALBUM_COLLECT_DELAY)
    except asyncio.CancelledError:
        return

    buffer = _ALBUM_BUFFERS.pop(key, None)
    if buffer is None:
        return
    try:
        await _parse_import_album(message, state, scope, buffer)
    except asyncio.CancelledError:  # pragma: no cover — отмена при остановке
        raise
    except Exception:  # noqa: BLE001 — фоновая задача не должна падать молча
        logger.exception("Failed to process schedule album %s", key)


async def _parse_import_album(
    message: Message,
    state: FSMContext,
    scope: str,
    buffer: dict,
) -> None:
    """Скачать все файлы альбома и сделать ОДИН вызов `draft_schedule`.

    Лимиты (10 файлов, 10 МБ на файл, разрешённые форматы) проверяются до
    скачивания: не тратим трафик на заведомо неприемлемый альбом.
    """
    if await state.get_state() != ScheduleStates.waiting_for_import.state:
        # Пока шёл сбор, пользователь отменил импорт или начал другой сценарий.
        return
    data = await state.get_data()
    if data.get("import_scope") != scope:
        return

    parts = buffer.get("parts") or []
    if len(parts) > MAX_SCHEDULE_ALBUM_FILES:
        await message.answer(
            SCHEDULE_ALBUM_TOO_MANY_TEXT,
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    candidates: list[dict] = []
    for index, part in enumerate(parts, start=1):
        candidate = _file_candidate(part, index=index)
        if candidate is None:
            # Один неподдерживаемый файл отменяет весь альбом: разобрать его
            # частично значило бы сохранить расписание неполным.
            await message.answer(
                SCHEDULE_UNSUPPORTED_FORMAT_TEXT,
                reply_markup=await _import_input_markup(state, scope),
            )
            return
        file_size = candidate.get("file_size")
        if file_size is not None and file_size > MAX_SCHEDULE_FILE_BYTES:
            await message.answer(
                SCHEDULE_FILE_TOO_LARGE_TEXT,
                reply_markup=await _import_input_markup(state, scope),
            )
            return
        candidates.append(candidate)

    files: list[dict] = []
    for candidate in candidates:
        try:
            raw = await _download_file_bytes(message.bot, candidate["file_id"])
        except Exception:  # noqa: BLE001 — падение скачивания не должно ронять polling
            logger.exception(
                "Failed to download schedule file %s", candidate["file_id"]
            )
            await message.answer(
                SCHEDULE_IMPORT_DOWNLOAD_ERROR_TEXT,
                reply_markup=await _import_input_markup(state, scope),
            )
            return
        files.append(
            {
                "file_base64": base64.b64encode(raw).decode("ascii"),
                "filename": candidate["filename"],
                "mime_type": candidate["mime_type"],
            }
        )

    source: dict = {"files": files}
    caption = buffer.get("caption")
    if caption:
        # Подпись альбома часто содержит название группы/семестра — отдаём
        # её модели как текст вместе с файлами.
        source["raw_text"] = caption

    await _parse_import_source(message, state, scope, source)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_import),
    F.photo | F.document,
)
async def handle_import_file(message: Message, state: FSMContext) -> None:
    """Импорт из фото/документа: одиночное сообщение или альбом."""
    scope = await _current_import_scope(message, state)
    if scope is None:
        return

    if message.media_group_id is not None:
        # Альбом: части приходят отдельными апдейтами, собираем их по ключу и
        # разбираем один раз по таймеру (константа ALBUM_COLLECT_DELAY).
        await _collect_album_part(message, state, scope)
        return

    candidate = _file_candidate(message)
    if candidate is None:
        # .pdf/.docx и прочее: состояние не сбрасываем, ждём другой файл.
        await message.answer(
            SCHEDULE_UNSUPPORTED_FORMAT_TEXT,
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    file_size = candidate.get("file_size")
    if file_size is not None and file_size > MAX_SCHEDULE_FILE_BYTES:
        await message.answer(
            SCHEDULE_FILE_TOO_LARGE_TEXT,
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    try:
        raw = await _download_file_bytes(message.bot, candidate["file_id"])
    except Exception:  # noqa: BLE001 — падение скачивания не должно ронять polling
        logger.exception(
            "Failed to download schedule file %s", candidate["file_id"]
        )
        await message.answer(
            SCHEDULE_IMPORT_DOWNLOAD_ERROR_TEXT,
            reply_markup=await _import_input_markup(state, scope),
        )
        return

    await _parse_import_source(
        message,
        state,
        scope,
        {
            "file_base64": base64.b64encode(raw).decode("ascii"),
            "filename": candidate["filename"],
            "mime_type": candidate["mime_type"],
        },
    )


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(ScheduleStates.waiting_for_import),
    ~F.text,
)
async def handle_import_other_media(
    message: Message, state: FSMContext
) -> None:
    """Стикер, голосовое и прочее: просим фото, таблицу или текст."""
    scope = await _current_import_scope(message, state)
    if scope is None:
        return
    await message.answer(
        SCHEDULE_IMPORT_OTHER_MEDIA_TEXT,
        reply_markup=await _import_input_markup(state, scope),
    )


async def _fresh_import_data(
    callback: CallbackQuery, state: FSMContext
) -> dict | None:
    """Данные актуального предпросмотра; None — кнопки устарели."""
    data = await state.get_data()
    current = await state.get_state()
    if (
        current != ScheduleStates.confirming_import.state
        or not data.get("import_draft")
        or not (data.get("import_slots") or [])
        or callback.message is None
        or callback.message.message_id != data.get("import_draft_message_id")
    ):
        return None
    return data


async def _render_import_preview(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Вернуться из подтверждения к предпросмотру без потери черновика."""
    data = await _fresh_import_data(callback, state)
    if data is None:
        await callback.answer(SCHEDULE_IMPORT_STALE_TEXT, show_alert=True)
        return
    scope = data.get("import_scope")
    if scope not in SCOPES:
        await _clear_keep_view_context(state)
        await callback.answer(MISSING_SCOPE_TEXT, show_alert=True)
        return
    text, keyboard = format_schedule_draft(
        data["import_draft"],
        scope=scope,
        has_existing=bool(data.get("import_has_existing")),
    )
    await _edit_message(callback, text, keyboard)
    await callback.answer()


async def _save_import(
    callback: CallbackQuery, state: FSMContext, *, replace: bool
) -> None:
    """Записать предпросмотр и открыть «Эта неделя» в той же области."""
    data = await _fresh_import_data(callback, state)
    if data is None:
        # Кнопки старого предпросмотра: состояние уже другое или это не то
        # сообщение. Сохранять по ним нельзя — иначе подтвердится чужой набор.
        await callback.answer(SCHEDULE_IMPORT_STALE_TEXT, show_alert=True)
        return

    scope = data.get("import_scope")
    if scope not in SCOPES:
        await _clear_keep_view_context(state)
        await callback.answer(MISSING_SCOPE_TEXT, show_alert=True)
        return
    slots = data["import_slots"]

    try:
        await api_client.bulk_save_schedule(
            callback.from_user.id,
            slots,
            scope=scope,
            replace=replace,
        )
    except ApiError as error:
        if error.status_code == 403:
            await _clear_keep_view_context(state)
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        if error.status_code == 404:
            await _clear_keep_view_context(state)
            await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
            return
        _log_api_error(error, "bulk_save_schedule")
        # Состояние не сбрасываем: кнопку можно нажать повторно.
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on bulk_save_schedule: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _clear_keep_view_context(state)
    rendered = await _start_view(
        send=False,
        target=callback,
        state=state,
        view_mode=SCHEDULE_NAV_THIS_WEEK,
        scope=scope,
    )
    if rendered:
        await callback.answer(SCHEDULE_IMPORT_SAVED_TOAST)


@router.callback_query(F.data == "sched_imp:save:append")
async def handle_import_append(callback: CallbackQuery, state: FSMContext) -> None:
    """«Дополнить»: добавить распознанное к существующим парам."""
    await _save_import(callback, state, replace=False)


@router.callback_query(F.data == "sched_imp:save:replace")
@router.callback_query(F.data == "sched_imp:replace")
async def handle_import_replace(callback: CallbackQuery, state: FSMContext) -> None:
    """«Заменить целиком»: сначала подтверждение, потом запись."""
    data = await _fresh_import_data(callback, state)
    if data is None:
        await callback.answer(SCHEDULE_IMPORT_STALE_TEXT, show_alert=True)
        return
    if not bool(data.get("import_has_existing")):
        # В пустой области заменять нечего — сохраняем как обычно.
        await _save_import(callback, state, replace=False)
        return
    await _edit_message(
        callback,
        SCHEDULE_IMPORT_REPLACE_CONFIRM_TEXT,
        schedule_import_replace_confirm_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "sched_imp:replace:ok")
async def handle_import_replace_confirm(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Да, заменить» — единственный путь к замене расписания целиком."""
    await _save_import(callback, state, replace=True)


@router.callback_query(F.data == "sched_imp:replace:cancel")
async def handle_import_replace_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Отмена» в подтверждении замены — назад в предпросмотр."""
    await _render_import_preview(callback, state)


async def _cancel_import(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить импорт и вернуться в `schedule.manage` выбранной области."""
    data = await state.get_data()
    scope = data.get("import_scope")
    _reset_album_buffers()
    await _clear_keep_view_context(state)
    if scope not in SCOPES:
        scope = "personal"
    await _render_manage(
        callback, scope, toast=SCHEDULE_IMPORT_CANCELLED_TEXT
    )


@router.callback_query(F.data == "sched_imp:discard")
async def handle_import_discard(callback: CallbackQuery, state: FSMContext) -> None:
    """«Назад»/«Отмена» с экрана ввода или предпросмотра."""
    current = await state.get_state()
    if current == ScheduleStates.waiting_for_import.state:
        # На экране ввода отбрасывать нечего: сразу в manage.
        await _cancel_import(callback, state)
        return
    data = await _fresh_import_data(callback, state)
    if data is None:
        await callback.answer(SCHEDULE_IMPORT_STALE_TEXT, show_alert=True)
        return
    await _edit_message(
        callback,
        SCHEDULE_IMPORT_DISCARD_CONFIRM_TEXT,
        schedule_import_discard_confirm_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "sched_imp:cancel")
async def handle_import_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Старый callback «Отмена»: ведёт туда же, что «Назад» из импорта."""
    await handle_import_discard(callback, state)


@router.callback_query(F.data == "sched_imp:discard:ok")
async def handle_import_discard_confirm(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Да, отбросить»: черновик удаляется, возвращаемся в manage."""
    await _cancel_import(callback, state)


@router.callback_query(F.data == "sched_imp:discard:cancel")
async def handle_import_discard_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Отмена» в подтверждении отбрасывания — назад в предпросмотр."""
    await _render_import_preview(callback, state)
