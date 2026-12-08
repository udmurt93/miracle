"""Раздел «Расписание» VK-бота (Шаг 27.4).

Просмотр расписания на сегодня/завтра/неделю в трёх областях (действующее,
общее, личное) и импорт из файлов через LLM: собрать фото/документы, получить
черновик с бэкенда, показать предпросмотр и сохранить «Дополнить»/«Заменить».

Длинные списки пар листаются: VK не даёт больше 10 кнопок и 6 рядов.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import httpx

from bot import api_client
from bot.api_client import ApiError
from vk_bot import formatting, media
from vk_bot.keyboards import (
    onboarding_keyboard,
    schedule_draft_keyboard,
    schedule_import_files_keyboard,
    schedule_import_scope_keyboard,
    schedule_view_keyboard,
)

logger = logging.getLogger("miracle.vk_bot.schedule")

STATE_IMPORT_FILES = "sched_import_files"
SCHEDULE_STATES = frozenset({STATE_IMPORT_FILES})

MAX_IMPORT_FILES = 10
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
NOT_IN_GROUP_TEXT = "Вы не в группе."
NO_GROUP_HINT = (
    "Расписание показывается участникам группы. Создайте группу или "
    "войдите по коду приглашения."
)
IMPORT_CANCELLED_TEXT = "Импорт отменён."
IMPORT_EMPTY_TEXT = "Пришлите хотя бы один файл или текст расписания."
IMPORT_SAVED_TEXT = "✅ Расписание сохранено."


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
    if error.status_code == 403:
        return "Менять общее расписание может только владелец группы."
    if error.status_code == 404:
        return NOT_IN_GROUP_TEXT
    if error.status_code == 400:
        return "Не удалось разобрать расписание. Проверьте файл или текст."
    if error.status_code == 413:
        return "Файл слишком большой: максимум 10 МБ."
    if error.status_code in (502, 503):
        return "Распознавание временно недоступно. Попробуйте позже."
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


async def _load_entries(user_id: int, scope: str) -> list[dict] | None:
    """Слоты выбранной области; None — пользователь не в группе."""
    return await api_client.list_schedule(user_id, scope=scope, platform="vk")


def _week_start(today: date) -> date:
    return today - timedelta(days=today.weekday())


def _render(
    entries: list[dict],
    *,
    view: str,
    scope: str,
    page: int,
    today: date,
    schedule_mode: str,
    week_parity: str | None,
) -> tuple[str, int]:
    if not entries:
        return formatting.format_schedule_empty(scope), 1
    if view == "week":
        return formatting.format_schedule_week(
            entries,
            _week_start(today),
            scope=scope,
            page=page,
            schedule_mode=schedule_mode,
            current_week_parity=week_parity,
            today=today,
        )
    target = today + timedelta(days=1 if view == "tomorrow" else 0)
    return formatting.format_schedule_day(
        entries,
        target,
        scope=scope,
        page=page,
        schedule_mode=schedule_mode,
        current_week_parity=week_parity,
        today=today,
    )


async def handle_schedule(bot, message) -> None:
    """Открыть расписание на сегодня (действующая область)."""
    await _show_schedule(bot, message, view="today", scope="effective", page=0)


async def handle_import(bot, message) -> None:
    """`/import` — сразу перейти к выбору области импорта."""
    await _start_import(bot, message)


async def _show_schedule(
    bot,
    event,
    *,
    view: str = "today",
    scope: str = "effective",
    page: int = 0,
) -> None:
    user_id = _user_id(event)
    try:
        status = await api_client.get_my_group(user_id, platform="vk")
    except ApiError as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        await _show(bot, event, NO_GROUP_HINT, onboarding_keyboard())
        return

    try:
        entries = await _load_entries(user_id, scope)
    except ApiError as error:
        _log_error(error, "list_schedule")
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "list_schedule")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return

    if entries is None:
        await _show(bot, event, NO_GROUP_HINT, onboarding_keyboard())
        return

    text, pages = _render(
        entries,
        view=view,
        scope=scope,
        page=page,
        today=date.today(),
        schedule_mode=str(status.get("schedule_mode") or "weekly"),
        week_parity=status.get("current_week_parity"),
    )
    page = max(0, min(page, pages - 1))
    await _show(
        bot,
        event,
        text,
        schedule_view_keyboard(
            active=view, scope=scope, page=page, total_pages=pages
        ),
    )


# --- импорт расписания ---


async def _can_edit_group(user_id: int) -> bool:
    try:
        status = await api_client.get_my_group(user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        return False
    return bool(status and status.get("is_owner"))


async def _start_import(bot, event) -> None:
    user_id = _user_id(event)
    try:
        status = await api_client.get_my_group(user_id, platform="vk")
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    if status is None:
        await _show(bot, event, NO_GROUP_HINT, onboarding_keyboard())
        return
    can_edit_group = bool(status.get("is_owner"))
    bot.fsm.clear(user_id)
    await _show(
        bot,
        event,
        "🤖 Импорт расписания\nЧью область расписания загружаем?",
        schedule_import_scope_keyboard(can_edit_group),
    )


async def _import_scope(bot, event, scope: str) -> None:
    user_id = _user_id(event)
    if scope not in ("group", "personal"):
        return
    if scope == "group" and not await _can_edit_group(user_id):
        await _show(
            bot,
            event,
            "Общее расписание может менять только владелец группы. "
            "Доступен личный импорт.",
        )
        return
    bot.fsm.clear(user_id)
    bot.fsm.set_state(user_id, STATE_IMPORT_FILES)
    bot.fsm.update_data(
        user_id,
        import_scope=scope,
        import_files=[],
        import_text=None,
    )
    await _show(
        bot,
        event,
        formatting.format_schedule_import_prompt(scope, 0, False),
        schedule_import_files_keyboard(),
    )


def _import_counts(bot, user_id: int) -> tuple[str, int, bool]:
    data = bot.fsm.get_data(user_id)
    scope = str(data.get("import_scope") or "personal")
    files = list(data.get("import_files") or [])
    has_text = bool(data.get("import_text"))
    return scope, len(files), has_text


async def _show_import_prompt(bot, event, toast: str | None = None) -> None:
    user_id = _user_id(event)
    scope, count, has_text = _import_counts(bot, user_id)
    text = formatting.format_schedule_import_prompt(scope, count, has_text)
    if toast:
        text = f"{toast}\n\n{text}"
    await _show(bot, event, text, schedule_import_files_keyboard())


async def _recognize(bot, event) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    scope = str(data.get("import_scope") or "personal")
    files = list(data.get("import_files") or [])
    raw_text = data.get("import_text")
    if not files and not raw_text:
        return {"type": "show_snackbar", "text": IMPORT_EMPTY_TEXT}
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
        if error.status_code in (400, 413, 502, 503):
            bot.fsm.clear(user_id)
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "draft_schedule")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}

    bot.fsm.update_data(user_id, import_draft=draft)
    await _show(
        bot,
        event,
        formatting.format_schedule_draft(draft, scope),
        schedule_draft_keyboard()
        if draft.get("slots")
        else schedule_import_files_keyboard(),
    )
    return None


async def _confirm(bot, event, mode: str) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    draft = data.get("import_draft") or {}
    slots = list(draft.get("slots") or [])
    if not slots:
        return {"type": "show_snackbar", "text": IMPORT_EMPTY_TEXT}
    scope = str(data.get("import_scope") or "personal")
    try:
        await api_client.bulk_save_schedule(
            user_id,
            slots,
            scope=scope,
            replace=mode == "replace",
            platform="vk",
        )
    except ApiError as error:
        _log_error(error, "bulk_save_schedule")
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "bulk_save_schedule")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
    bot.fsm.clear(user_id)
    await _show_schedule(bot, event, view="week", scope=scope, page=0)
    return {"type": "show_snackbar", "text": IMPORT_SAVED_TEXT}


async def _collect_file(bot, message) -> bool:
    """Добавить вложения сообщения в набор импорта."""
    user_id = _user_id(message)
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
                f"К импорту можно приложить не больше {MAX_IMPORT_FILES} файлов.",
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
    bot.fsm.update_data(user_id, import_files=files)
    await _show_import_prompt(
        bot,
        message,
        "✅ Файл добавлен." if added == 1 else "✅ Файлы добавлены.",
    )
    return True


async def handle_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")
    payload = callback.payload
    user_id = _user_id(callback)

    if command == "sched:view":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=str(payload.get("scope") or "effective"),
            page=int(payload.get("page") or 0),
        )
        return None

    if command == "sched:scope":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=str(payload.get("scope") or "effective"),
            page=0,
        )
        return None

    if command == "sched:page":
        await _show_schedule(
            bot,
            callback,
            view=str(payload.get("view") or "today"),
            scope=str(payload.get("scope") or "effective"),
            page=int(payload.get("page") or 0),
        )
        return None

    if command == "sched:import":
        await _start_import(bot, callback)
        return None

    if command == "sched:import_scope":
        await _import_scope(bot, callback, str(payload.get("scope") or ""))
        return None

    if command == "sched:recognize":
        return await _recognize(bot, callback)

    if command == "sched:confirm":
        return await _confirm(bot, callback, str(payload.get("mode") or "append"))

    if command == "sched:cancel":
        bot.fsm.clear(user_id)
        from vk_bot.keyboards import empty_inline_keyboard

        await _show(bot, callback, IMPORT_CANCELLED_TEXT, empty_inline_keyboard())
        return None

    logger.info("Unknown VK schedule callback: %s", command)
    return None


async def handle_state_text(bot, message) -> bool:
    """Текст в режиме импорта: добавляем к источнику распознавания."""
    user_id = _user_id(message)
    if bot.fsm.get_state(user_id) != STATE_IMPORT_FILES:
        return False
    text = (message.text or "").strip()
    if text:
        data = bot.fsm.get_data(user_id)
        existing = (data.get("import_text") or "").strip()
        combined = f"{existing}\n{text}".strip() if existing else text
        bot.fsm.update_data(user_id, import_text=combined)
        await _show_import_prompt(bot, message, "✅ Текст добавлен.")
    return True


async def handle_state_media(bot, message) -> bool:
    """Фото/файл в режиме импорта расписания."""
    if bot.fsm.get_state(_user_id(message)) != STATE_IMPORT_FILES:
        return False
    return await _collect_file(bot, message)


__all__ = [
    "SCHEDULE_STATES",
    "STATE_IMPORT_FILES",
    "handle_callback",
    "handle_import",
    "handle_schedule",
    "handle_state_media",
    "handle_state_text",
]
