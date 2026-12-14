"""Раздел «Расписание» VK-бота (Шаги 27.4, 28.5).

Повторяет пользовательские сценарии Telegram-бота:

* просмотр — четыре вкладки: сегодня / завтра / эта неделя / следующая;
* настройка (`⚙️ Настроить`): общее расписание группы (владелец) или личное;
* добавление, правка и удаление пар по дням, заполнение дня списком;
* копирование общего расписания в личное и его сброс;
* режим `weekly`/`biweekly` и чётность идущей недели;
* импорт фото/файлом/текстом: черновик → предпросмотр → дополнить/заменить.

Текст экранов собирают те же форматтеры, что в Telegram (`bot.formatting`),
поэтому паритет проверяется построчно; из HTML-строк убирается разметка.
Клавиатуры VK строятся отдельно: не больше 10 кнопок и 6 рядов.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from datetime import date, timedelta

import httpx

from bot import api_client
from bot import formatting as bots_fmt
from bot.api_client import ApiError
from vk_bot import media
from vk_bot.keyboards import (
    SCHEDULE_DAY_PAGE_SIZE,
    SCHEDULE_PAGE_SIZE,
    empty_inline_keyboard,
    onboarding_keyboard,
    schedule_add_cancel_keyboard,
    schedule_clear_confirm_keyboard,
    schedule_day_edit_keyboard,
    schedule_day_fill_preview_keyboard,
    schedule_delete_confirm_keyboard,
    schedule_draft_keyboard,
    schedule_empty_keyboard,
    schedule_import_discard_keyboard,
    schedule_import_input_keyboard,
    schedule_import_replace_keyboard,
    schedule_manage_keyboard,
    schedule_mode_keyboard,
    schedule_parity_keyboard,
    schedule_settings_keyboard,
    schedule_view_keyboard,
    schedule_week_type_keyboard,
    schedule_weekdays_keyboard,
)
from bot_shared.texts import (
    NOT_IN_GROUP_TEXT,
    OWNER_ONLY_TEXT,
    SCHEDULE_CLEAR_CONFIRM_TEXT,
    SCHEDULE_IMPORT_CANCELLED_TEXT,
    SCHEDULE_IMPORT_DISCARD_CONFIRM_TEXT,
    SCHEDULE_IMPORT_EMPTY_TEXT,
    SCHEDULE_IMPORT_FILES_LIMIT_TEXT,
    SCHEDULE_IMPORT_PARSE_ERROR_TEXT,
    SCHEDULE_IMPORT_PROMPT_TEMPLATE,
    SCHEDULE_IMPORT_REPLACE_CONFIRM_TEXT,
    SCHEDULE_IMPORT_SAVED_TOAST,
    SCHEDULE_IMPORT_SCOPE_LOCKED_TEXT,
    SCHEDULE_IMPORT_STALE_TEXT,
    SCHEDULE_SCOPE_GROUP_LABEL,
    SCHEDULE_SCOPE_PERSONAL_LABEL,
)

logger = logging.getLogger("miracle.vk_bot.schedule")

STATE_IMPORT_FILES = "sched_import_files"
STATE_ADD_SUBJECT = "sched_add_subject"
STATE_ADD_WEEK_TYPE = "sched_add_week_type"
STATE_PARITY = "sched_parity"
SCHEDULE_STATES = frozenset(
    {STATE_IMPORT_FILES, STATE_ADD_SUBJECT, STATE_ADD_WEEK_TYPE, STATE_PARITY}
)

MAX_IMPORT_FILES = 10
# Пауза на дособирание частей альбома: VK может прислать выбранные фото
# несколькими сообщениями подряд, как TG-альбом.
IMPORT_COLLECT_DELAY = 0.7
SCOPES = ("group", "personal")
WEEK_VIEWS = (bots_fmt.SCHEDULE_NAV_THIS_WEEK, bots_fmt.SCHEDULE_NAV_NEXT_WEEK)
VIEW_OFFSETS = {
    bots_fmt.SCHEDULE_NAV_TODAY: 0,
    bots_fmt.SCHEDULE_NAV_TOMORROW: 1,
}

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
ADD_CANCELLED_TEXT = "Добавление отменено."
ENTRY_DELETED_TEXT = "Удалено"
ENTRY_NOT_FOUND_TEXT = "Запись не найдена"
SUBJECT_EMPTY_TEXT = "Название предмета не может быть пустым. Напишите ещё раз:"
MISSING_WEEKDAY_TEXT = (
    "Не понял, на какой день добавить предмет. Откройте /schedule заново."
)
MISSING_SCOPE_TEXT = (
    "Не понял, какое расписание менять. Откройте /schedule заново."
)
MODE_UPDATED_TEXT = "Режим обновлён"
WEEKLY_MODE_TEXT = "Включён режим одной недели"
IMPORT_UNAVAILABLE_TEXT = (
    "Сервис распознавания временно недоступен, попробуйте позже."
)

CFG_TITLE_TEXT = "⚙️ Настройка расписания\n\nВыберите, что настроить:"
COPY_DONE_TEXT = "Личное расписание создано"
CLEAR_DONE_TEXT = "Личное расписание сброшено"
GROUP_SCHEDULE_EMPTY_TEXT = "Общее расписание пустое"
WEEKDAY_PROMPT_TEXT = "Выберите день недели:"

# Маркеры чётности: текст с ними — список пар, а не одно название предмета.
PARITY_TEXT_MARKERS = ("чёт", "чет", "нечёт", "нечет", "числ", "знам")
SLOT_DETAIL_FIELDS = ("lesson_number", "lesson_time", "room", "teacher")


# VK не принимает сообщение длиннее ~4096 символов, а `bot.edit` уходит в
# отправку двумя сообщениями уже после 4000. Держим запас и листаем только
# те редкие экраны, которые действительно не влезают в одно сообщение.
VK_TEXT_SAFE_LIMIT = 3900


def _plain(text: str) -> str:
    """HTML-форматтер TG → обычный текст VK."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def _is_callback(event) -> bool:
    return hasattr(event, "event_id")


def _user_id(event) -> int:
    return int(event.user_id)


def _peer_id(event) -> int:
    return int(event.peer_id)


async def _show(bot, event, text: str, keyboard: dict | None = None) -> None:
    # Тексты расписания приходят из общих TG-форматтеров с HTML; VK его не
    # понимает, поэтому разметку снимаем в одной точке.
    text = _plain(text)
    if _is_callback(event):
        await bot.edit(event, text, keyboard)
    elif keyboard is not None:
        await bot.send(_peer_id(event), text, keyboard=keyboard)
    else:
        await bot.send(_peer_id(event), text)


def _snackbar(text: str) -> dict:
    return {"type": "show_snackbar", "text": text}


def _log_error(error: Exception, context: str) -> None:
    if isinstance(error, ApiError):
        logger.warning(
            "Backend returned %s on %s: %s", error.status_code, context, error.detail
        )
    else:
        logger.warning("Backend unavailable on %s: %s", context, error)


def _api_error_text(error: ApiError) -> str:
    if error.status_code == 403:
        return OWNER_ONLY_TEXT
    if error.status_code == 404:
        return NOT_IN_GROUP_TEXT
    if error.status_code == 400:
        return "Не удалось разобрать расписание. Проверьте файл или текст."
    if error.status_code == 413:
        return "Файл слишком большой: максимум 10 МБ."
    # 5xx и сеть — всегда «сервис недоступен». Текст про распознавание
    # показываем только в самом импорте (`_fallback_single_subject`), иначе
    # ошибка list_schedule выглядела бы как сбой LLM.
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def _mode(status: dict) -> str:
    return str(status.get("schedule_mode") or bots_fmt.SCHEDULE_MODE_WEEKLY)


def _parity(status: dict) -> str | None:
    return status.get("current_week_parity")


def _has_group(status: dict) -> bool:
    return bool(status.get("has_group_schedule"))


def _has_personal(status: dict) -> bool:
    return bool(status.get("has_personal_schedule"))


async def _load_status(user_id: int) -> dict | None:
    return await api_client.get_my_group(user_id, platform="vk")


async def _load_entries(user_id: int, scope: str) -> list[dict] | None:
    """Слоты выбранной области; None — пользователь не в группе."""
    return await api_client.list_schedule(user_id, scope=scope, platform="vk")


VIEW_CONTEXT_KEY = "schedule_view_context"


def _default_scope(status: dict) -> str:
    """Область просмотра по умолчанию: общая, если она настроена."""
    return "group" if _has_group(status) else "personal"


def _scope_has_schedule(status: dict, scope: str) -> bool:
    return _has_personal(status) if scope == "personal" else _has_group(status)


def _remember_view_context(
    bot, user_id: int, view: str, scope: str, page: int = 1
) -> None:
    bot.fsm.update_data(
        user_id,
        **{VIEW_CONTEXT_KEY: {"view": view, "scope": scope, "page": page}},
    )


def _clear_keep_view_context(bot, user_id: int) -> None:
    """Сбросить ввод/черновик, не теряя вкладку, область и страницу."""
    _cancel_import_collect(user_id)
    context = bot.fsm.get_data(user_id).get(VIEW_CONTEXT_KEY)
    bot.fsm.set_state(user_id, None)
    bot.fsm.set_data(user_id, {})
    if isinstance(context, dict) and context.get("view"):
        bot.fsm.set_data(user_id, {VIEW_CONTEXT_KEY: context})


def _recall_view_context(bot, user_id: int) -> tuple[str, str | None, int]:
    context = bot.fsm.get_data(user_id).get(VIEW_CONTEXT_KEY)
    if not isinstance(context, dict):
        return bots_fmt.SCHEDULE_NAV_TODAY, None, 1
    view = _normalize_view(context.get("view"))
    scope = context.get("scope")
    page = context.get("page")
    return (
        view,
        scope if scope in SCOPES else None,
        page if isinstance(page, int) and page > 0 else 1,
    )


# --- просмотр ---


def _normalize_view(view: str | None) -> str:
    """Старый `week` — алиас «эта неделя»; незнакомое — «сегодня»."""
    value = bots_fmt.normalize_schedule_view(view or "today")
    if value not in (*VIEW_OFFSETS, *WEEK_VIEWS):
        return bots_fmt.SCHEDULE_NAV_TODAY
    return value


async def _render_view(
    user_id: int, status: dict, view: str, scope: str, page: int = 1
) -> tuple[str, int] | None:
    """Текст вкладки и число страниц. Сборка — форматтерами TG.

    По умолчанию показываем весь день/неделю одним сообщением, как в TG.
    Пагинация остаётся только аварийным путём для расписаний, которые
    физически не влезают в лимит текста VK.
    """
    entries = await _load_entries(user_id, scope)
    items = await api_client.list_homework(
        user_id, include_archived=False, platform="vk"
    )
    if entries is None or items is None:
        return None

    mode = _mode(status)
    parity = _parity(status)
    is_personal = scope == "personal"
    if view in WEEK_VIEWS:
        _, _, _, week_entries = bots_fmt.week_entries_for_view(
            entries,
            active=view,
            schedule_mode=mode,
            current_week_parity=parity,
        )
        text, _ = bots_fmt.format_schedule(
            entries,
            is_personal=is_personal,
            schedule_mode=mode,
            current_week_parity=parity,
            active=view,
            homework_items=items,
            telegram_user_id=user_id,
        )
        if len(_plain(text)) <= VK_TEXT_SAFE_LIMIT:
            return text, 1
        pages = bots_fmt.page_count(len(week_entries), SCHEDULE_PAGE_SIZE)
        page = max(1, min(int(page or 1), pages))
        text, _ = bots_fmt.format_schedule(
            entries,
            is_personal=is_personal,
            schedule_mode=mode,
            current_week_parity=parity,
            active=view,
            homework_items=items,
            telegram_user_id=user_id,
            page=page,
            page_size=SCHEDULE_PAGE_SIZE,
        )
        return text, pages

    target = date.today() + timedelta(days=VIEW_OFFSETS[view])
    day_entries = bots_fmt.day_entries_for_date(
        entries,
        target_date=target,
        schedule_mode=mode,
        current_week_parity=parity,
    )
    text, _ = bots_fmt.format_schedule_day(
        entries,
        items,
        user_id,
        target_date=target,
        view_mode=view,
        is_personal=is_personal,
        schedule_mode=mode,
        current_week_parity=parity,
    )
    if len(_plain(text)) <= VK_TEXT_SAFE_LIMIT:
        return text, 1
    pages = bots_fmt.page_count(len(day_entries), SCHEDULE_PAGE_SIZE)
    page = max(1, min(int(page or 1), pages))
    text, _ = bots_fmt.format_schedule_day(
        entries,
        items,
        user_id,
        target_date=target,
        view_mode=view,
        is_personal=is_personal,
        schedule_mode=mode,
        current_week_parity=parity,
        page=page,
        page_size=SCHEDULE_PAGE_SIZE,
    )
    return text, pages


async def _show_schedule(
    bot,
    event,
    *,
    view: str = bots_fmt.SCHEDULE_NAV_TODAY,
    scope: str | None = None,
    page: int = 1,
) -> None:
    user_id = _user_id(event)
    view = _normalize_view(view)
    _, context_scope, _ = _recall_view_context(bot, user_id)
    if scope not in SCOPES:
        scope = context_scope
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, _api_error_text(error) if isinstance(error, ApiError) else SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return

    if scope not in SCOPES:
        scope = _default_scope(status)
    _remember_view_context(bot, user_id, view, scope, page)

    if not _scope_has_schedule(status, scope):
        text, _ = bots_fmt.format_schedule_empty(
            bool(status.get("is_owner")),
            view=view,
            scope=scope,
            has_group=_has_group(status),
            has_personal=_has_personal(status),
        )
        await _show(
            bot,
            event,
            text,
            schedule_empty_keyboard(
                active=view,
                scope=scope,
                has_group=_has_group(status),
                has_personal=_has_personal(status),
            ),
        )
        return

    try:
        rendered = await _render_view(user_id, status, view, scope, page)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "list_schedule")
        await _show(bot, event, _api_error_text(error) if isinstance(error, ApiError) else SERVICE_UNAVAILABLE_TEXT)
        return
    if rendered is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return
    text, pages = rendered
    page = max(1, min(page, pages))
    _remember_view_context(bot, user_id, view, scope, page)

    await _show(
        bot,
        event,
        text,
        schedule_view_keyboard(active=view, scope=scope, page=page, pages=pages),
    )


async def handle_schedule(bot, message) -> None:
    """Открыть расписание на сегодня."""
    await _show_schedule(bot, message, view=bots_fmt.SCHEDULE_NAV_TODAY)


# --- настройка расписания ---


def _manage_text(status: dict, scope: str) -> str:
    return bots_fmt.format_schedule_manage_text(
        scope,
        schedule_mode=_mode(status),
        current_week_parity=_parity(status),
        has_group=_has_group(status),
        has_personal=_has_personal(status),
    )


def _manage_keyboard(status: dict, scope: str) -> dict:
    return schedule_manage_keyboard(
        scope,
        has_group=_has_group(status),
        has_personal=_has_personal(status),
        schedule_mode=_mode(status),
        is_owner=bool(status.get("is_owner")),
    )


async def _show_manage(bot, event, scope: str) -> dict | None:
    try:
        status = await _load_status(_user_id(event))
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return _snackbar(
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT
        )
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if scope == "group" and not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)
    await _show(bot, event, _manage_text(status, scope), _manage_keyboard(status, scope))
    return None


async def _handle_settings(bot, event) -> None:
    """`⚙️ Настроить`: владельцу — выбор области, участнику — личное меню."""
    try:
        status = await _load_status(_user_id(event))
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, _api_error_text(error) if isinstance(error, ApiError) else SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return

    if status.get("is_owner"):
        await _show(
            bot,
            event,
            CFG_TITLE_TEXT,
            schedule_settings_keyboard(
                has_group=_has_group(status),
                has_personal=_has_personal(status),
                is_owner=True,
            ),
        )
        return
    await _show(bot, event, _manage_text(status, "personal"), _manage_keyboard(status, "personal"))


async def _handle_settings_scope(bot, event, scope: str) -> dict | None:
    if scope not in SCOPES:
        return _snackbar(GENERIC_ERROR_TEXT)
    try:
        status = await _load_status(_user_id(event))
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return _snackbar(
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT
        )
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if scope == "group" and not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)
    await _show(bot, event, _manage_text(status, scope), _manage_keyboard(status, scope))
    return None


async def _handle_copy(bot, event) -> dict | None:
    user_id = _user_id(event)
    try:
        await api_client.copy_personal_schedule(user_id, platform="vk")
    except ApiError as error:
        _log_error(error, "copy_personal_schedule")
        if error.status_code == 400:
            return _snackbar(GROUP_SCHEDULE_EMPTY_TEXT)
        if error.status_code == 404:
            return _snackbar(NOT_IN_GROUP_TEXT)
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "copy_personal_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    await _show_manage(bot, event, "personal")
    return _snackbar(COPY_DONE_TEXT)


async def _handle_clear(bot, event) -> dict | None:
    """«🗑 Сбросить»: показать подтверждение, ничего не удаляя."""
    await _show(
        bot,
        event,
        SCHEDULE_CLEAR_CONFIRM_TEXT,
        schedule_clear_confirm_keyboard(),
    )
    return None


async def _handle_clear_cancel(bot, event) -> None:
    """«❌ Отмена» в подтверждении сброса — назад в manage личной области."""
    await _show_manage(bot, event, "personal")


async def _handle_clear_confirm(bot, event) -> dict | None:
    """Подтверждённый сброс личного расписания: снова действует общее."""
    user_id = _user_id(event)
    try:
        await api_client.clear_personal_schedule(user_id, platform="vk")
    except ApiError as error:
        _log_error(error, "clear_personal_schedule")
        if error.status_code == 404:
            return _snackbar(NOT_IN_GROUP_TEXT)
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "clear_personal_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    await _show_manage(bot, event, "personal")
    return _snackbar(CLEAR_DONE_TEXT)


# --- правка пар по дням ---


async def _handle_edit_scope(bot, event, scope: str) -> dict | None:
    if scope not in SCOPES:
        return _snackbar(GENERIC_ERROR_TEXT)
    try:
        status = await _load_status(_user_id(event))
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return _snackbar(
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT
        )
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if scope == "group" and not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)
    await _show(bot, event, WEEKDAY_PROMPT_TEXT, schedule_weekdays_keyboard(scope))
    return None


async def _show_day_edit(
    bot, event, scope: str, weekday: int, *, page: int = 0
) -> dict | None:
    """Экран правки дня: текст общий с TG, клавиатура VK с пагинацией."""
    user_id = _user_id(event)
    try:
        status = await _load_status(user_id)
        if status is None:
            await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
            return None
        if scope == "group" and not status.get("is_owner"):
            return _snackbar(OWNER_ONLY_TEXT)
        entries = await _load_entries(user_id, scope)
    except ApiError as error:
        _log_error(error, "list_schedule")
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "list_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    if entries is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None

    text, visible, pages, page = bots_fmt.format_schedule_day_edit_view(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_mode(status),
        page=page,
        page_size=SCHEDULE_DAY_PAGE_SIZE,
    )
    await _show(
        bot,
        event,
        text,
        schedule_day_edit_keyboard(
            visible, scope=scope, weekday=weekday, page=page, pages=pages
        ),
    )
    return None


async def _handle_eday(
    bot, event, scope: str, raw_weekday, raw_page: int = 0
) -> dict | None:
    try:
        weekday = int(raw_weekday)
        page = int(raw_page or 0)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)
    return await _show_day_edit(bot, event, scope, weekday, page=page)


async def _handle_delete(
    bot, event, scope, raw_weekday, raw_id, raw_page: int = 0
) -> dict | None:
    """Подтверждение удаления пары в том же экране дня."""
    try:
        weekday = int(raw_weekday)
        entry_id = int(raw_id)
        page = int(raw_page or 0)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)

    user_id = _user_id(event)
    try:
        status = await _load_status(user_id)
        entries = await _load_entries(user_id, scope)
    except ApiError as error:
        _log_error(error, "list_schedule")
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "list_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    if status is None or entries is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if scope == "group" and not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)

    entry = next(
        (item for item in entries if int(item.get("id") or 0) == entry_id), None
    )
    if entry is None:
        return _snackbar(ENTRY_NOT_FOUND_TEXT)

    text, _, _, _ = bots_fmt.format_schedule_day_edit_view(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_mode(status),
        page=page,
        page_size=SCHEDULE_DAY_PAGE_SIZE,
    )
    await _show(
        bot,
        event,
        bots_fmt.format_schedule_delete_confirm(
            text, subject=str(entry.get("subject") or "")
        ),
        schedule_delete_confirm_keyboard(scope, entry_id, weekday, page=page),
    )
    return None


async def _handle_delete_confirm(
    bot, event, scope, raw_weekday, raw_id, raw_page: int = 0
) -> dict | None:
    try:
        weekday = int(raw_weekday)
        entry_id = int(raw_id)
        page = int(raw_page or 0)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)

    try:
        await api_client.delete_schedule_entry(
            _user_id(event), entry_id, scope=scope, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "delete_schedule_entry")
        if error.status_code == 403:
            return _snackbar(OWNER_ONLY_TEXT)
        if error.status_code == 404:
            return _snackbar(ENTRY_NOT_FOUND_TEXT)
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "delete_schedule_entry")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)

    try:
        await _show_day_edit(bot, event, scope, weekday, page=page)
    except Exception:  # noqa: BLE001 — удаление важнее перерисовки
        logger.exception("Failed to rerender schedule day after delete")
    return _snackbar(ENTRY_DELETED_TEXT)


# --- заполнение дня ---


def _day_fill_prompt(weekday: int, mode: str) -> str:
    template = (
        bots_fmt.SCHEDULE_DAY_FILL_PROMPT_BIWEEKLY
        if mode == bots_fmt.SCHEDULE_MODE_BIWEEKLY
        else bots_fmt.SCHEDULE_DAY_FILL_PROMPT_WEEKLY
    )
    return template.format(day=bots_fmt.WEEKDAY_NAMES[weekday])


async def _load_status_for_add(bot, event, scope: str):
    """Проверить группу и права перед вводом пары. None — уже ответили."""
    user_id = _user_id(event)
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(
            bot,
            event,
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT,
        )
        return None
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if scope == "group" and not status.get("is_owner"):
        await _show(bot, event, OWNER_ONLY_TEXT)
        return None
    return status


async def _handle_add(bot, event, scope: str, raw_weekday) -> dict | None:
    """Начать добавление одной пары: в двух неделях сначала чётность."""
    try:
        weekday = int(raw_weekday)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)

    status = await _load_status_for_add(bot, event, scope)
    if status is None:
        return None

    user_id = _user_id(event)
    mode = _mode(status)
    _clear_keep_view_context(bot, user_id)
    bot.fsm.update_data(
        user_id,
        add_scope=scope,
        add_weekday=weekday,
        add_schedule_mode=mode,
        add_mode="single",
        add_week_type="every",
    )
    if mode == bots_fmt.SCHEDULE_MODE_BIWEEKLY:
        bot.fsm.set_state(user_id, STATE_ADD_WEEK_TYPE)
        await _show(
            bot,
            event,
            bots_fmt.WEEK_TYPE_PROMPT_TEMPLATE.format(
                day=bots_fmt.WEEKDAY_NAMES[weekday]
            ),
            schedule_week_type_keyboard(scope, weekday),
        )
        return None

    bot.fsm.set_state(user_id, STATE_ADD_SUBJECT)
    await _show(
        bot,
        event,
        bots_fmt.SUBJECT_PROMPT_SINGLE_TEMPLATE.format(
            day=bots_fmt.WEEKDAY_NAMES[weekday]
        ),
        schedule_add_cancel_keyboard(),
    )
    return None


async def _handle_wtype(
    bot, event, scope: str, raw_weekday, week_type: str
) -> dict | None:
    """Выбран тип недели: просим название одной пары."""
    try:
        weekday = int(raw_weekday)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if (
        scope not in SCOPES
        or not 0 <= weekday <= 6
        or week_type not in ("every", "odd", "even")
    ):
        return _snackbar(GENERIC_ERROR_TEXT)

    status = await _load_status_for_add(bot, event, scope)
    if status is None:
        return None

    user_id = _user_id(event)
    bot.fsm.update_data(
        user_id,
        add_scope=scope,
        add_weekday=weekday,
        add_schedule_mode=_mode(status),
        add_mode="single",
        add_week_type=week_type,
    )
    bot.fsm.set_state(user_id, STATE_ADD_SUBJECT)
    await _show(
        bot,
        event,
        bots_fmt.SUBJECT_PROMPT_WITH_TYPE_TEMPLATE.format(
            day=bots_fmt.WEEKDAY_NAMES[weekday],
            week_type=bots_fmt.WEEK_TYPE_LABELS.get(week_type, week_type),
        ),
        schedule_add_cancel_keyboard(),
    )
    return None


async def _handle_fill(bot, event, scope: str, raw_weekday) -> dict | None:
    """Заполнить день текстом: LLM → предпросмотр → подтверждение."""
    try:
        weekday = int(raw_weekday)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)

    status = await _load_status_for_add(bot, event, scope)
    if status is None:
        return None

    user_id = _user_id(event)
    mode = _mode(status)
    _clear_keep_view_context(bot, user_id)
    bot.fsm.set_state(user_id, STATE_ADD_SUBJECT)
    bot.fsm.update_data(
        user_id,
        add_scope=scope,
        add_weekday=weekday,
        add_schedule_mode=mode,
        add_mode="fill",
        add_week_type=None,
    )
    await _show(
        bot, event, _day_fill_prompt(weekday, mode), schedule_add_cancel_keyboard()
    )
    return None


def _normalize_draft_slots(draft: dict) -> list[dict]:
    """Слоты черновика для `POST /schedule/bulk`: пары + детали занятия."""
    slots: list[dict] = []
    for slot in draft.get("slots") or []:
        payload = {
            "weekday": slot.get("weekday"),
            "subject": slot.get("subject"),
            "week_type": slot.get("week_type") or "every",
        }
        for field in SLOT_DETAIL_FIELDS:
            value = slot.get(field)
            if value not in (None, ""):
                payload[field] = value
        slots.append(payload)
    return slots


def _looks_like_single_subject(text: str) -> bool:
    """Похоже ли сообщение на одно название предмета (fallback без LLM)."""
    stripped = (text or "").strip()
    if not stripped or "\n" in stripped:
        return False
    if "," in stripped or ";" in stripped:
        return False
    return not any(marker in stripped.casefold() for marker in PARITY_TEXT_MARKERS)


async def _day_edit_text(user_id: int, scope: str, weekday: int) -> str | None:
    status = await _load_status(user_id)
    if status is None:
        return None
    entries = await _load_entries(user_id, scope)
    if entries is None:
        return None
    text, _ = bots_fmt.format_schedule_day_edit(
        entries,
        weekday=weekday,
        scope=scope,
        schedule_mode=_mode(status),
    )
    return text


async def _finish_day_fill(
    bot, message, scope: str, weekday: int, count: int, *, confirmation: str | None = None
) -> None:
    confirmation = confirmation or bots_fmt.SCHEDULE_DAY_FILL_ADDED_TEMPLATE.format(
        count=count
    )
    try:
        text = await _day_edit_text(_user_id(message), scope, weekday)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "list_schedule")
        text = None
    if text is None:
        await _show(bot, message, confirmation)
        return
    await _show(bot, message, f"{confirmation}\n\n{text}")


async def _fallback_single_subject(bot, message, scope: str, weekday: int, text: str) -> None:
    """Сохранить одну пару без LLM, если распознавание недоступно."""
    user_id = _user_id(message)
    if not _looks_like_single_subject(text):
        await _show(bot, message, IMPORT_UNAVAILABLE_TEXT)
        return
    try:
        await api_client.add_schedule_entry(
            user_id,
            weekday,
            text,
            week_type="every",
            scope=scope,
            platform="vk",
        )
    except ApiError as error:
        _log_error(error, "add_schedule_entry")
        if error.status_code == 400:
            await _show(bot, message, SUBJECT_EMPTY_TEXT)
            return
        _clear_keep_view_context(bot, user_id)
        await _show(bot, message, OWNER_ONLY_TEXT if error.status_code == 403 else _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "add_schedule_entry")
        _clear_keep_view_context(bot, user_id)
        await _show(bot, message, SERVICE_UNAVAILABLE_TEXT)
        return

    _clear_keep_view_context(bot, user_id)
    await _finish_day_fill(bot, message, scope, weekday, count=1)


async def _handle_subject_text(bot, message) -> None:
    """Название одной пары или список пар для заполнения дня."""
    user_id = _user_id(message)
    data = bot.fsm.get_data(user_id)
    scope = data.get("add_scope")
    weekday = data.get("add_weekday")
    text = (message.text or "").strip()
    if scope not in SCOPES:
        _clear_keep_view_context(bot, user_id)
        await _show(bot, message, MISSING_SCOPE_TEXT)
        return
    if not isinstance(weekday, int):
        _clear_keep_view_context(bot, user_id)
        await _show(bot, message, MISSING_WEEKDAY_TEXT)
        return

    if data.get("add_mode") != "fill":
        if not text:
            await _show(bot, message, SUBJECT_EMPTY_TEXT, schedule_add_cancel_keyboard())
            return
        week_type = data.get("add_week_type") or "every"
        try:
            await api_client.add_schedule_entry(
                user_id,
                weekday,
                text,
                week_type=week_type,
                scope=scope,
                platform="vk",
            )
        except ApiError as error:
            _log_error(error, "add_schedule_entry")
            if error.status_code == 400:
                await _show(bot, message, SUBJECT_EMPTY_TEXT, schedule_add_cancel_keyboard())
                return
            if error.status_code == 403:
                _clear_keep_view_context(bot, user_id)
                await _show(bot, message, OWNER_ONLY_TEXT)
                return
            if error.status_code == 404:
                _clear_keep_view_context(bot, user_id)
                await _show(bot, message, NOT_IN_GROUP_TEXT, onboarding_keyboard())
                return
            await _show(bot, message, _api_error_text(error), schedule_add_cancel_keyboard())
            return
        except httpx.HTTPError as error:
            _log_error(error, "add_schedule_entry")
            await _show(bot, message, SERVICE_UNAVAILABLE_TEXT)
            return

        _clear_keep_view_context(bot, user_id)
        await _finish_day_fill(
            bot,
            message,
            scope,
            weekday,
            count=1,
            confirmation=bots_fmt.SCHEDULE_DAY_ADDED_TEXT,
        )
        return

    if not text:
        await _show(bot, message, SUBJECT_EMPTY_TEXT, schedule_add_cancel_keyboard())
        return

    try:
        draft = await api_client.draft_schedule(
            user_id,
            scope,
            raw_text=text,
            fixed_weekday=weekday,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code in (502, 503):
            _log_error(error, "draft_schedule")
            await _fallback_single_subject(bot, message, scope, weekday, text)
            return
        if error.status_code == 400:
            await _show(
                bot,
                message,
                bots_fmt.SCHEDULE_DAY_FILL_EMPTY_TEXT,
                schedule_add_cancel_keyboard(),
            )
            return
        _log_error(error, "draft_schedule")
        _clear_keep_view_context(bot, user_id)
        if error.status_code == 403:
            await _show(bot, message, OWNER_ONLY_TEXT)
        elif error.status_code == 404:
            await _show(bot, message, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        else:
            await _show(bot, message, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "draft_schedule")
        await _fallback_single_subject(bot, message, scope, weekday, text)
        return

    slots = _normalize_draft_slots(draft)
    if not slots:
        await _show(
            bot,
            message,
            bots_fmt.SCHEDULE_DAY_FILL_EMPTY_TEXT,
            schedule_add_cancel_keyboard(),
        )
        return

    bot.fsm.update_data(user_id, fill_slots=slots)
    preview = bots_fmt.format_schedule_day_fill_preview(
        slots,
        weekday=weekday,
        scope=scope,
        schedule_mode=data.get("add_schedule_mode") or "weekly",
    )
    await _show(
        bot, message, preview, schedule_day_fill_preview_keyboard(scope, weekday)
    )


async def _handle_fill_confirm(
    bot, event, scope: str, raw_weekday
) -> dict | None:
    try:
        weekday = int(raw_weekday)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)

    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    slots = data.get("fill_slots")
    if not isinstance(slots, list) or not slots:
        return _snackbar(bots_fmt.SCHEDULE_DAY_FILL_EMPTY_TEXT)

    try:
        await api_client.bulk_save_schedule(
            user_id, slots, scope=scope, replace=False, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "bulk_save_schedule")
        if error.status_code == 403:
            _clear_keep_view_context(bot, user_id)
            return _snackbar(OWNER_ONLY_TEXT)
        if error.status_code == 404:
            _clear_keep_view_context(bot, user_id)
            return _snackbar(NOT_IN_GROUP_TEXT)
        return _snackbar(_api_error_text(error))
    except httpx.HTTPError as error:
        _log_error(error, "bulk_save_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)

    count = len(slots)
    _clear_keep_view_context(bot, user_id)
    await _show_day_edit(bot, event, scope, weekday)
    return _snackbar(
        bots_fmt.SCHEDULE_DAY_FILL_ADDED_TEMPLATE.format(count=count)
    )


async def _handle_fill_cancel(
    bot, event, scope: str, raw_weekday
) -> dict | None:
    try:
        weekday = int(raw_weekday)
    except (TypeError, ValueError):
        return _snackbar(GENERIC_ERROR_TEXT)
    if scope not in SCOPES or not 0 <= weekday <= 6:
        return _snackbar(GENERIC_ERROR_TEXT)
    _clear_keep_view_context(bot, _user_id(event))
    return await _show_day_edit(bot, event, scope, weekday)


# --- режим недели ---


async def _show_mode_menu(bot, event) -> dict | None:
    """«🔄 Режим/чётность»: выбор режима внутри manage."""
    user_id = _user_id(event)
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return _snackbar(
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT
        )
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)

    _clear_keep_view_context(bot, user_id)
    await _show(
        bot,
        event,
        bots_fmt.format_schedule_mode_menu(_mode(status), _parity(status)),
        schedule_mode_keyboard(),
    )
    return None


async def _handle_mode_biweekly(bot, event) -> dict | None:
    """«Две недели»: явно спрашиваем, какая неделя идёт сейчас."""
    user_id = _user_id(event)
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return _snackbar(
            _api_error_text(error)
            if isinstance(error, ApiError)
            else SERVICE_UNAVAILABLE_TEXT
        )
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return None
    if not status.get("is_owner"):
        return _snackbar(OWNER_ONLY_TEXT)

    _clear_keep_view_context(bot, user_id)
    bot.fsm.set_state(user_id, STATE_PARITY)
    await _show(
        bot,
        event,
        bots_fmt.format_schedule_parity_prompt(_parity(status)),
        schedule_parity_keyboard(),
    )
    return None


async def _handle_mode_cancel(bot, event) -> None:
    """«❌ Отмена» в выборе режима — назад в manage без изменений."""
    _clear_keep_view_context(bot, _user_id(event))
    await _show_manage(bot, event, "group")


async def _handle_parity_cancel(bot, event) -> None:
    """«❌ Отмена» в выборе чётности — назад в manage без смены режима."""
    _clear_keep_view_context(bot, _user_id(event))
    await _show_manage(bot, event, "group")


async def _handle_mode_weekly(bot, event) -> dict | None:
    user_id = _user_id(event)
    try:
        await api_client.set_schedule_mode(
            user_id, bots_fmt.SCHEDULE_MODE_WEEKLY, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "set_schedule_mode")
        _clear_keep_view_context(bot, user_id)
        await _show_manage(bot, event, "group")
        return _snackbar(
            OWNER_ONLY_TEXT if error.status_code == 403 else _api_error_text(error)
        )
    except httpx.HTTPError as error:
        _log_error(error, "set_schedule_mode")
        _clear_keep_view_context(bot, user_id)
        await _show_manage(bot, event, "group")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    _clear_keep_view_context(bot, user_id)
    await _show_manage(bot, event, "group")
    return _snackbar(WEEKLY_MODE_TEXT)


async def _handle_parity(bot, event, parity: str) -> dict | None:
    if parity not in (bots_fmt.PARITY_ODD, bots_fmt.PARITY_EVEN):
        return _snackbar(GENERIC_ERROR_TEXT)
    user_id = _user_id(event)
    try:
        await api_client.set_schedule_mode(
            user_id,
            bots_fmt.SCHEDULE_MODE_BIWEEKLY,
            current_week_parity=parity,
            platform="vk",
        )
    except ApiError as error:
        _log_error(error, "set_schedule_mode")
        _clear_keep_view_context(bot, user_id)
        await _show_manage(bot, event, "group")
        return _snackbar(
            OWNER_ONLY_TEXT if error.status_code == 403 else _api_error_text(error)
        )
    except httpx.HTTPError as error:
        _log_error(error, "set_schedule_mode")
        _clear_keep_view_context(bot, user_id)
        await _show_manage(bot, event, "group")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    _clear_keep_view_context(bot, user_id)
    await _show_manage(bot, event, "group")
    return _snackbar(MODE_UPDATED_TEXT)


# --- импорт расписания ---


def _import_scope_label(scope: str) -> str:
    """Каноническая подпись области импорта (раздел 6.2)."""
    return (
        SCHEDULE_SCOPE_PERSONAL_LABEL
        if scope == "personal"
        else SCHEDULE_SCOPE_GROUP_LABEL
    )


def _import_prompt_text(scope: str) -> str:
    """Приглашение экрана ввода импорта."""
    return SCHEDULE_IMPORT_PROMPT_TEMPLATE.format(
        scope=_import_scope_label(scope)
    )


def _import_can_edit_group(data: dict) -> bool:
    return bool(data.get("import_can_edit_group"))


def _import_input_keyboard(data: dict) -> dict:
    return schedule_import_input_keyboard(
        str(data.get("import_scope") or "personal"),
        _import_can_edit_group(data),
    )


# Отложенное распознавание после вложений: VK может слать части альбома
# отдельными сообщениями. Один таймер на пользователя, новый ввод его сдвигает.
_IMPORT_COLLECT_TASKS: dict[int, asyncio.Task] = {}


def _cancel_import_collect(user_id: int) -> None:
    """Отменить ожидающее авто-распознавание пользователя."""
    task = _IMPORT_COLLECT_TASKS.pop(user_id, None)
    if task is not None and not task.done():
        task.cancel()


def _schedule_import_collect(bot, message) -> None:
    """Запустить авто-распознавание после паузы на дособирание файлов."""
    user_id = _user_id(message)
    _cancel_import_collect(user_id)
    _IMPORT_COLLECT_TASKS[user_id] = asyncio.create_task(
        _collect_import_after_delay(bot, message)
    )


async def _collect_import_after_delay(bot, message) -> None:
    try:
        await asyncio.sleep(IMPORT_COLLECT_DELAY)
    except asyncio.CancelledError:
        return
    _IMPORT_COLLECT_TASKS.pop(_user_id(message), None)
    try:
        await _flush_import_collect(bot, message)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — фоновая задача не должна падать молча
        logger.exception(
            "Failed to recognize VK schedule import for %s", _user_id(message)
        )


async def _flush_import_collect(bot, message) -> None:
    """Распознать накопленный источник, если импорт всё ещё активен."""
    user_id = _user_id(message)
    _cancel_import_collect(user_id)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES:
        return
    data = bot.fsm.get_data(user_id)
    if not (data.get("import_files") or data.get("import_text")):
        return
    await _recognize(bot, message)


async def _start_import(bot, event, scope: str | None = None) -> None:
    """Открыть `schedule.import` в выбранной области."""
    user_id = _user_id(event)
    _cancel_import_collect(user_id)
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return

    is_owner = bool(status.get("is_owner"))
    if scope not in SCOPES:
        # Участнику доступна только личная область (раздел 6.2).
        scope = "group" if is_owner else "personal"
    if scope == "group" and not is_owner:
        scope = "personal"

    _clear_keep_view_context(bot, user_id)
    bot.fsm.set_state(user_id, STATE_IMPORT_FILES)
    bot.fsm.update_data(
        user_id,
        import_scope=scope,
        import_can_edit_group=is_owner,
        import_files=[],
        import_text=None,
        import_draft=None,
        import_has_existing=None,
        import_source_seq=0,
    )
    await _show(
        bot,
        event,
        _import_prompt_text(scope),
        schedule_import_input_keyboard(scope, is_owner),
    )


async def _import_scope(bot, event, scope: str) -> None:
    """Сменить область на экране ввода: незавершённый ввод сбрасывается."""
    user_id = _user_id(event)
    _cancel_import_collect(user_id)
    if scope not in SCOPES:
        return
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        _clear_keep_view_context(bot, user_id)
        await _show(bot, event, NOT_IN_GROUP_TEXT, onboarding_keyboard())
        return
    is_owner = bool(status.get("is_owner"))
    if scope == "group" and not is_owner:
        await _show(bot, event, OWNER_ONLY_TEXT)
        return

    data = bot.fsm.get_data(user_id)
    if data.get("import_draft"):
        # На этапе предпросмотра область уже не меняется.
        return _snackbar(SCHEDULE_IMPORT_SCOPE_LOCKED_TEXT)

    _clear_keep_view_context(bot, user_id)
    bot.fsm.set_state(user_id, STATE_IMPORT_FILES)
    bot.fsm.update_data(
        user_id,
        import_scope=scope,
        import_can_edit_group=is_owner,
        import_files=[],
        import_text=None,
        import_draft=None,
        import_has_existing=None,
        import_source_seq=0,
    )
    await _show(
        bot,
        event,
        _import_prompt_text(scope),
        schedule_import_input_keyboard(scope, is_owner),
    )
    return None


async def _import_has_existing(user_id: int, scope: str) -> bool | None:
    try:
        status = await _load_status(user_id)
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return None
    if status is None:
        return None
    return _has_personal(status) if scope == "personal" else _has_group(status)


def _import_api_error(error: ApiError) -> str:
    """Текст ошибки распознавания; 400/413 объясняют, что делать дальше."""
    if error.status_code == 403:
        return OWNER_ONLY_TEXT
    if error.status_code == 404:
        return NOT_IN_GROUP_TEXT
    if error.status_code == 400:
        return SCHEDULE_IMPORT_PARSE_ERROR_TEXT
    if error.status_code == 413:
        return "Файл слишком большой: максимум 10 МБ."
    if error.status_code in (502, 503) or error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def _bump_import_source(bot, user_id: int) -> int:
    """Новый источник: старый ответ LLM не должен перебить актуальный."""
    data = bot.fsm.get_data(user_id)
    sequence = int(data.get("import_source_seq") or 0) + 1
    bot.fsm.update_data(user_id, import_source_seq=sequence)
    return sequence


def _import_source_current(bot, user_id: int, scope: str, sequence: int) -> bool:
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES:
        return False
    data = bot.fsm.get_data(user_id)
    return (
        str(data.get("import_scope") or "personal") == scope
        and int(data.get("import_source_seq") or 0) == sequence
    )


async def _recognize(bot, event) -> None:
    """Распознать текущий источник и показать предпросмотр.

    Ошибки показываются сообщением (а не snackbar): в VK распознавание
    запускается входящим сообщением, а не нажатием кнопки.
    """
    user_id = _user_id(event)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES:
        await _show(bot, event, SCHEDULE_IMPORT_STALE_TEXT)
        return
    data = bot.fsm.get_data(user_id)
    scope = str(data.get("import_scope") or "personal")
    sequence = int(data.get("import_source_seq") or 0)
    files = list(data.get("import_files") or [])
    raw_text = data.get("import_text")
    if not files and not raw_text:
        await _show(
            bot, event, SCHEDULE_IMPORT_EMPTY_TEXT, _import_input_keyboard(data)
        )
        return

    # Источник уже забран в локальные переменные: следующий файл/текст
    # начнёт новый источник, а не дополнит уже отправленный в LLM.
    bot.fsm.update_data(
        user_id, import_files=[], import_text=None, import_draft=None
    )
    try:
        draft = await api_client.draft_schedule(
            user_id,
            scope,
            raw_text=raw_text,
            files=files or None,
            platform="vk",
        )
    except ApiError as error:
        _log_error(error, "draft_schedule")
        if error.status_code in (403, 404):
            _clear_keep_view_context(bot, user_id)
            await _show(
                bot,
                event,
                _import_api_error(error),
                onboarding_keyboard() if error.status_code == 404 else None,
            )
            return
        # 400/413/5xx оставляют экран ввода: пользователь повторит ввод.
        if _import_source_current(bot, user_id, scope, sequence):
            await _show(
                bot, event, _import_api_error(error), _import_input_keyboard(data)
            )
        return
    except httpx.HTTPError as error:
        _log_error(error, "draft_schedule")
        if _import_source_current(bot, user_id, scope, sequence):
            await _show(
                bot,
                event,
                SERVICE_UNAVAILABLE_TEXT,
                _import_input_keyboard(data),
            )
        return

    if not _import_source_current(bot, user_id, scope, sequence):
        return
    if not (draft.get("slots") or []):
        # Ошибка распознавания не пишет частичные данные.
        await _show(
            bot, event, SCHEDULE_IMPORT_EMPTY_TEXT, _import_input_keyboard(data)
        )
        return

    has_existing = await _import_has_existing(user_id, scope)
    if has_existing is None:
        _clear_keep_view_context(bot, user_id)
        await _show(bot, event, NOT_IN_GROUP_TEXT)
        return
    if not _import_source_current(bot, user_id, scope, sequence):
        return

    bot.fsm.update_data(
        user_id,
        import_draft=draft,
        import_has_existing=has_existing,
    )
    text, _ = bots_fmt.format_schedule_draft(
        draft, scope=scope, has_existing=has_existing
    )
    await _show(
        bot, event, text, schedule_draft_keyboard(has_existing)
    )


def _fresh_preview(data: dict) -> bool:
    """Актуальный предпросмотр: черновик со слотами ещё в FSM."""
    draft = data.get("import_draft") or {}
    return bool(draft.get("slots"))


async def _show_preview(bot, event) -> dict | None:
    """Вернуться из подтверждения к предпросмотру без потери черновика."""
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES or not _fresh_preview(
        data
    ):
        return _snackbar(SCHEDULE_IMPORT_STALE_TEXT)
    scope = str(data.get("import_scope") or "personal")
    has_existing = bool(data.get("import_has_existing"))
    text, _ = bots_fmt.format_schedule_draft(
        data["import_draft"], scope=scope, has_existing=has_existing
    )
    await _show(bot, event, text, schedule_draft_keyboard(has_existing))
    return None


async def _save_import(bot, event, *, replace: bool) -> dict | None:
    """Записать предпросмотр и открыть «Эта неделя» в той же области."""
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES or not _fresh_preview(
        data
    ):
        return _snackbar(SCHEDULE_IMPORT_STALE_TEXT)
    scope = str(data.get("import_scope") or "personal")
    slots = list(data["import_draft"]["slots"])
    try:
        await api_client.bulk_save_schedule(
            user_id,
            slots,
            scope=scope,
            replace=replace,
            platform="vk",
        )
    except ApiError as error:
        _log_error(error, "bulk_save_schedule")
        if error.status_code in (403, 404):
            _clear_keep_view_context(bot, user_id)
        # Ошибка сохранения не теряет предпросмотр: можно повторить.
        return _snackbar(_import_api_error(error))
    except httpx.HTTPError as error:
        _log_error(error, "bulk_save_schedule")
        return _snackbar(SERVICE_UNAVAILABLE_TEXT)
    _clear_keep_view_context(bot, user_id)
    await _show_schedule(
        bot, event, view=bots_fmt.SCHEDULE_NAV_THIS_WEEK, scope=scope
    )
    return _snackbar(SCHEDULE_IMPORT_SAVED_TOAST)


async def _confirm(bot, event, mode: str) -> dict | None:
    """Старый callback `sched:confirm`: замена теперь только через confirm."""
    if mode == "replace":
        return await _start_replace(bot, event)
    return await _save_import(bot, event, replace=False)


async def _start_replace(bot, event) -> dict | None:
    """«Заменить целиком»: показать подтверждение, ничего не удаляя."""
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES or not _fresh_preview(
        data
    ):
        return _snackbar(SCHEDULE_IMPORT_STALE_TEXT)
    if not bool(data.get("import_has_existing")):
        # В пустой области заменять нечего — сохраняем как обычно.
        return await _save_import(bot, event, replace=False)
    await _show(
        bot,
        event,
        SCHEDULE_IMPORT_REPLACE_CONFIRM_TEXT,
        schedule_import_replace_keyboard(),
    )
    return None


async def _replace_confirm(bot, event) -> dict | None:
    return await _save_import(bot, event, replace=True)


async def _cancel_import(bot, event) -> dict | None:
    """Отменить импорт и вернуться в `schedule.manage` выбранной области."""
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    scope = str(data.get("import_scope") or "personal")
    _clear_keep_view_context(bot, user_id)
    if scope not in SCOPES:
        scope = "personal"
    await _show_manage(bot, event, scope)
    return _snackbar(SCHEDULE_IMPORT_CANCELLED_TEXT)


async def _start_discard(bot, event) -> dict | None:
    """«Назад»/«Отмена»: на вводе — сразу в manage, в предпросмотре — вопрос."""
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    if bot.fsm.get_state(user_id) == STATE_IMPORT_FILES and not _fresh_preview(
        data
    ):
        return await _cancel_import(bot, event)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES or not _fresh_preview(
        data
    ):
        return _snackbar(SCHEDULE_IMPORT_STALE_TEXT)
    await _show(
        bot,
        event,
        SCHEDULE_IMPORT_DISCARD_CONFIRM_TEXT,
        schedule_import_discard_keyboard(),
    )
    return None


async def _collect_file(bot, message) -> bool:
    """Добавить вложения сообщения и запустить авто-распознавание."""
    user_id = _user_id(message)
    data = bot.fsm.get_data(user_id)
    if data.get("import_draft"):
        # Новый файл после предпросмотра — новый источник. Старые кнопки
        # предпросмотра станут stale: черновика больше нет.
        bot.fsm.update_data(
            user_id, import_files=[], import_text=None, import_draft=None
        )
        data = bot.fsm.get_data(user_id)
    files = list(data.get("import_files") or [])
    incoming_list = media.extract_attachments(message.raw)
    if not incoming_list:
        await bot.send(_peer_id(message), "Принимаю только фото и файлы.")
        return True
    added = 0
    for incoming in incoming_list:
        if len(files) >= MAX_IMPORT_FILES:
            await bot.send(
                _peer_id(message),
                SCHEDULE_IMPORT_FILES_LIMIT_TEXT.format(limit=MAX_IMPORT_FILES),
            )
            break
        try:
            payload = await media.download_attachment(bot.api, incoming)
        except media.AttachmentTooLarge:
            await bot.send(_peer_id(message), "Файл слишком большой: максимум 10 МБ.")
            continue
        except httpx.HTTPError as error:
            _log_error(error, "download_attachment")
            await bot.send(_peer_id(message), SERVICE_UNAVAILABLE_TEXT)
            continue
        files.append(
            {
                "file_base64": payload["file_base64"],
                "filename": payload["filename"],
                "mime_type": payload["mime_type"],
            }
        )
        added += 1
    if added == 0:
        return True
    _bump_import_source(bot, user_id)
    updates: dict = {"import_files": files}
    caption = (message.text or "").strip()
    if caption and not data.get("import_text"):
        # Подпись к фото — часть того же источника, как caption в TG.
        updates["import_text"] = caption
    bot.fsm.update_data(user_id, **updates)
    _schedule_import_collect(bot, message)
    return True


# --- диспетчеризация ---


async def handle_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")
    payload = callback.payload
    user_id = _user_id(callback)

    if command == "sched:view":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=payload.get("scope"),
        )
        return None

    if command == "sched:scope":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=payload.get("scope"),
        )
        return None

    if command == "sched:page":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=payload.get("scope"),
            page=int(payload.get("page") or 1),
        )
        return None

    if command == "sched:back":
        view, scope, page = _recall_view_context(bot, user_id)
        await _show_schedule(
            bot, callback, view=view, scope=scope, page=page
        )
        return None

    if command == "sched:cfg":
        await _handle_settings(bot, callback)
        return None

    if command == "sched:cfg_scope":
        return await _handle_settings_scope(
            bot, callback, str(payload.get("scope") or "")
        )

    if command == "sched:copy":
        return await _handle_copy(bot, callback)

    if command == "sched:clear":
        return await _handle_clear(bot, callback)

    if command == "sched:clear_ok":
        return await _handle_clear_confirm(bot, callback)

    if command == "sched:clear_cancel":
        await _handle_clear_cancel(bot, callback)
        return None

    if command == "sched:edit":
        return await _handle_edit_scope(
            bot, callback, str(payload.get("scope") or "")
        )

    if command == "sched:eday":
        return await _handle_eday(
            bot,
            callback,
            str(payload.get("scope") or ""),
            payload.get("weekday"),
            payload.get("page") or 0,
        )

    if command == "sched:del":
        return await _handle_delete(
            bot,
            callback,
            str(payload.get("scope") or ""),
            payload.get("weekday"),
            payload.get("id"),
            payload.get("page") or 0,
        )

    if command == "sched:del_ok":
        return await _handle_delete_confirm(
            bot,
            callback,
            str(payload.get("scope") or ""),
            payload.get("weekday"),
            payload.get("id"),
            payload.get("page") or 0,
        )

    if command == "sched:del_cancel":
        # «Отмена» в подтверждении удаления возвращает в тот же день.
        return await _handle_eday(
            bot,
            callback,
            str(payload.get("scope") or ""),
            payload.get("weekday"),
            payload.get("page") or 0,
        )

    if command == "sched:add":
        return await _handle_add(
            bot, callback, str(payload.get("scope") or ""), payload.get("weekday")
        )

    if command == "sched:wtype":
        return await _handle_wtype(
            bot,
            callback,
            str(payload.get("scope") or ""),
            payload.get("weekday"),
            str(payload.get("week_type") or ""),
        )

    if command == "sched:fill":
        return await _handle_fill(
            bot, callback, str(payload.get("scope") or ""), payload.get("weekday")
        )

    if command == "sched:fill_confirm":
        return await _handle_fill_confirm(
            bot, callback, str(payload.get("scope") or ""), payload.get("weekday")
        )

    if command == "sched:fill_cancel":
        return await _handle_fill_cancel(
            bot, callback, str(payload.get("scope") or ""), payload.get("weekday")
        )

    if command == "sched:add_cancel":
        if bot.fsm.get_state(user_id) == STATE_PARITY:
            _clear_keep_view_context(bot, user_id)
            await _show_manage(bot, callback, "group")
            return None
        data = bot.fsm.get_data(user_id)
        scope = data.get("add_scope")
        weekday = data.get("add_weekday")
        _clear_keep_view_context(bot, user_id)
        if scope in SCOPES and isinstance(weekday, int):
            await _show_day_edit(bot, callback, scope, weekday)
            return None
        await _show(bot, callback, ADD_CANCELLED_TEXT, empty_inline_keyboard())
        return None

    if command == "sched:mode_open":
        return await _show_mode_menu(bot, callback)

    if command == "sched:mode_cancel":
        await _handle_mode_cancel(bot, callback)
        return None

    if command == "sched:parity_cancel":
        await _handle_parity_cancel(bot, callback)
        return None

    if command == "sched:mode":
        mode = str(payload.get("mode") or "")
        if mode == "weekly":
            return await _handle_mode_weekly(bot, callback)
        if mode == "biweekly":
            return await _handle_mode_biweekly(bot, callback)
        return _snackbar(GENERIC_ERROR_TEXT)

    if command == "sched:mode_weekly":
        return await _handle_mode_weekly(bot, callback)

    if command == "sched:parity":
        return await _handle_parity(
            bot, callback, str(payload.get("parity") or "")
        )

    if command == "sched:imp_start":
        await _start_import(
            bot, callback, str(payload.get("scope") or "") or None
        )
        return None

    if command == "sched:import":
        # Старый вход «Импорт»: экран тот же, область — по правам.
        await _start_import(bot, callback, str(payload.get("scope") or "") or None)
        return None

    if command == "sched:import_scope":
        return await _import_scope(
            bot, callback, str(payload.get("scope") or "")
        )

    if command == "sched:confirm":
        return await _confirm(
            bot, callback, str(payload.get("mode") or "append")
        )

    if command == "sched:replace":
        return await _start_replace(bot, callback)

    if command == "sched:replace_ok":
        return await _replace_confirm(bot, callback)

    if command == "sched:replace_cancel":
        return await _show_preview(bot, callback)

    if command == "sched:discard":
        return await _start_discard(bot, callback)

    if command == "sched:discard_ok":
        return await _cancel_import(bot, callback)

    if command == "sched:discard_cancel":
        return await _show_preview(bot, callback)

    if command == "sched:cancel":
        return await _start_discard(bot, callback)

    logger.info("Unknown VK schedule callback: %s", command)
    return None


async def handle_state_text(bot, message) -> bool:
    """Текст в FSM расписания: пары дня, чётность или источник импорта."""
    user_id = _user_id(message)
    state = bot.fsm.get_state(user_id)

    if state == STATE_ADD_SUBJECT:
        await _handle_subject_text(bot, message)
        return True

    if state == STATE_ADD_WEEK_TYPE:
        data = bot.fsm.get_data(user_id)
        scope = data.get("add_scope")
        weekday = data.get("add_weekday")
        if scope in SCOPES and isinstance(weekday, int):
            await _show(
                bot,
                message,
                bots_fmt.WEEK_TYPE_PROMPT_TEMPLATE.format(
                    day=bots_fmt.WEEKDAY_NAMES[weekday]
                ),
                schedule_week_type_keyboard(scope, weekday),
            )
        else:
            await _show(bot, message, MISSING_WEEKDAY_TEXT)
        return True

    if state == STATE_PARITY:
        await _show(
            bot,
            message,
            bots_fmt.format_schedule_parity_prompt(None),
            schedule_parity_keyboard(),
        )
        return True

    if state != STATE_IMPORT_FILES:
        return False
    text = (message.text or "").strip()
    if text:
        _cancel_import_collect(user_id)
        _bump_import_source(bot, user_id)
        # Как в TG: текст распознаётся сразу, без отдельной кнопки. Файлы,
        # накопленные до текста, считаем частью того же сообщения-источника.
        bot.fsm.update_data(user_id, import_text=text, import_draft=None)
        await _recognize(bot, message)
    return True


async def handle_state_media(bot, message) -> bool:
    """Фото/файл в FSM расписания."""
    state = bot.fsm.get_state(_user_id(message))
    if state == STATE_ADD_SUBJECT:
        await _show(bot, message, bots_fmt.TEXT_EXPECTED_HINT)
        return True
    if state == STATE_ADD_WEEK_TYPE:
        await _show(bot, message, bots_fmt.TEXT_EXPECTED_HINT)
        return True
    if state != STATE_IMPORT_FILES:
        return False
    return await _collect_file(bot, message)


__all__ = [
    "SCHEDULE_STATES",
    "STATE_ADD_SUBJECT",
    "STATE_ADD_WEEK_TYPE",
    "STATE_IMPORT_FILES",
    "STATE_PARITY",
    "handle_callback",
    "handle_schedule",
    "handle_state_media",
    "handle_state_text",
]
