"""Раздел «Задания» VK-бота (Шаги 27.4, 28.8).

Полный паритет с Telegram-ботом: список актуальных/архивных/личных заданий,
карточка с отметкой выполнения и файлами, правка предмета/описания/срока/
вложений, удаление с подтверждением. Добавление — только свободным текстом:
черновик (`draft_homework`) → предпросмотр → подтверждение, как в TG.

VK ограничивает inline-клавиатуру 10 кнопками и 6 рядами, поэтому список
показывает по два задания на страницу, а действия живут в карточке.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta

import httpx

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import (
    HOMEWORK_ADD_PROMPT_TEXT,
    HOMEWORK_EDIT_APPLIED_TEXT,
    HOMEWORK_EDIT_STALE_PREVIEW_TEXT,
    HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT,
    HOMEWORK_MANUAL_DEADLINE_PROMPT,
    HOMEWORK_MANUAL_DESCRIPTION_PROMPT,
    HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT,
    HOMEWORK_MANUAL_SUBJECT_PROMPT,
    MAX_EDIT_CLARIFICATION_ROUNDS,
    NOT_IN_GROUP_TEXT,
    SEARCH_EMPTY_QUERY_TEXT,
)
from vk_bot import formatting, media
from vk_bot.formatting import MENU_HINT_TEXT

logger = logging.getLogger("miracle.vk_bot.homework")

# --- состояния FSM ---
STATE_EDIT_SUBJECT = "hw_edit_subject"
STATE_EDIT_DESCRIPTION = "hw_edit_description"
STATE_EDIT_DEADLINE = "hw_edit_deadline"
STATE_EDIT_ATTACHMENT = "hw_edit_attachment"
STATE_EDIT_TEXT = "hw_edit_text"
STATE_EDIT_CLARIFY = "hw_edit_clarify"
STATE_EDIT_PREVIEW = "hw_edit_preview"
STATE_EDIT_MANUAL = "hw_edit_manual"
STATE_SEARCH = "hw_search"
STATE_DRAFT_CONFIRM = "hw_draft_confirm"
STATE_DRAFT_CLARIFY = "hw_draft_clarify"
STATE_MANUAL_SUBJECT = "hw_manual_subject"
STATE_MANUAL_DESCRIPTION = "hw_manual_description"
STATE_MANUAL_DEADLINE = "hw_manual_deadline"

HOMEWORK_STATES = frozenset(
    {
        STATE_EDIT_SUBJECT,
        STATE_EDIT_DESCRIPTION,
        STATE_EDIT_DEADLINE,
        STATE_EDIT_ATTACHMENT,
        STATE_EDIT_TEXT,
        STATE_EDIT_CLARIFY,
        STATE_EDIT_PREVIEW,
        STATE_EDIT_MANUAL,
        STATE_SEARCH,
        STATE_DRAFT_CONFIRM,
        STATE_DRAFT_CLARIFY,
        STATE_MANUAL_SUBJECT,
        STATE_MANUAL_DESCRIPTION,
        STATE_MANUAL_DEADLINE,
    }
)

MAX_ATTACHMENTS = 5
TEXT_EXPECTED_HINT = "Здесь нужен текст. Пришлите сообщением, пожалуйста."
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
STALE_TEXT = "Задание не найдено или уже недоступно."
EDIT_SUBJECT_PROMPT = (
    "📚 Новый предмет одним сообщением. Дефис «-» убирает предмет."
)
EDIT_DESCRIPTION_PROMPT = "📝 Новое описание задания одним сообщением."
EDIT_DEADLINE_PROMPT = (
    "📅 Новая дата в формате ДД.ММ.ГГГГ или ДД.ММ. Непонятный формат — "
    "повторим без потери шага."
)
EDIT_ATTACHMENT_PROMPT = "📎 Пришлите фото или файл (не больше 10 МБ)."

# --- свободный текст — черновик ДЗ (Шаг 28.2) ---
MAX_CLARIFICATION_ROUNDS = 5
STALE_DRAFT_TEXT = "Это подтверждение устарело, отправьте задание заново"
CLARIFICATION_PROMPT_TEXT = "Напишите уточнение: предмет, дату или что уточнить."
ATTACHMENT_CAPTION_PROMPT_TEXT = (
    "Добавьте к файлу подпись с предметом и заданием "
    "(или сначала отправьте текст задания, а затем прикрепите файл к черновику)."
)



def _is_callback(event) -> bool:
    return hasattr(event, "event_id")


def _user_id(event) -> int:
    return int(event.user_id)


def _peer_id(event) -> int:
    return int(event.peer_id)


async def _show(bot, event, text: str, keyboard: dict | None = None) -> None:
    """Показать экран: callback редактируем, сообщение — отправляем."""
    if _is_callback(event):
        await bot.edit(event, text, keyboard)
    elif keyboard is not None:
        await bot.send(_peer_id(event), text, keyboard=keyboard)
    else:
        await bot.send(_peer_id(event), text)


async def _send_menu(bot, event, text: str) -> None:
    await bot.send_main_menu(_peer_id(event), text)


def _api_error_text(error: ApiError) -> str:
    if error.status_code == 403:
        return "У вас нет права менять это задание."
    if error.status_code == 404:
        return STALE_TEXT
    if error.status_code == 422:
        return "Проверьте данные: описание не должно быть пустым."
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


def _log_error(error: Exception, context: str) -> None:
    if isinstance(error, ApiError):
        if error.status_code not in (403, 404, 422):
            logger.warning(
                "Backend returned %s on %s: %s",
                error.status_code,
                context,
                error.detail,
            )
        return
    logger.warning("Backend unavailable on %s: %s", context, error)


async def _onboarding(bot, event) -> None:
    await _show(
        bot,
        event,
        NOT_IN_GROUP_TEXT,
        keyboards_onboarding(),
    )


def keyboards_onboarding() -> dict:
    from vk_bot.keyboards import onboarding_keyboard

    return onboarding_keyboard()


# --- свободный текст: черновик ДЗ (Шаг 28.2) ---


def _draft_error_text(error: ApiError) -> tuple[str, dict | None]:
    """Ошибка черновика — те же тексты, что в TG, но для VK."""
    if error.status_code == 404:
        return "Сначала нажмите /start", None
    if error.status_code == 400:
        return NOT_IN_GROUP_TEXT, keyboards_onboarding()
    if error.status_code == 403:
        return (
            "У вас нет права добавлять задания. "
            "Попросите владельца группы выдать его.",
            None,
        )
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT, None
    return GENERIC_ERROR_TEXT, None


def _manual_draft_from(raw_text: str, fallback: dict | None = None) -> dict:
    """Ручной черновик без LLM: сохраняем уже введённые поля и вложения."""
    draft = dict(fallback or {})
    if not (draft.get("description") or "").strip():
        draft["description"] = raw_text
    if "subject" not in draft:
        draft["subject"] = None
    if "deadline" not in draft:
        draft["deadline"] = None
    draft["deadline_from_schedule"] = False
    draft["needs_clarification"] = False
    draft["clarification_question"] = None
    draft["is_duplicate"] = False
    draft["duplicate_of_id"] = None
    draft["duplicate_description"] = None
    draft["manual"] = True
    return draft


def _draft_keyboard(data: dict) -> dict:
    from vk_bot.keyboards import (
        homework_draft_keyboard,
        homework_manual_keyboard,
    )

    draft = data.get("draft") or {}
    if draft.get("manual"):
        return homework_manual_keyboard(
            scope=data.get("draft_scope") or "group",
            can_toggle_scope=bool(data.get("draft_can_post")),
        )
    return homework_draft_keyboard(
        bool(draft.get("is_duplicate")),
        scope=data.get("draft_scope") or "group",
        can_toggle_scope=bool(data.get("draft_can_post")),
    )


def _draft_text(data: dict) -> str:
    draft = data.get("draft") or {}
    formatter = (
        formatting.format_homework_manual_draft
        if draft.get("manual")
        else formatting.format_homework_draft
    )
    return formatter(
        draft,
        attachments_count=len(data.get("draft_attachments") or []),
        scope=data.get("draft_scope") or "group",
        can_toggle_scope=bool(data.get("draft_can_post")),
    )


async def _start_manual_draft(
    bot,
    event,
    raw_text: str,
    clarifications: list[str],
    attachments: list[dict],
    scope: str,
    can_post: bool,
    *,
    fallback_draft: dict | None = None,
) -> dict:
    """Открыть ручное заполнение, не теряя текст, вложения и область."""
    user_id = _user_id(event)
    draft = _manual_draft_from(raw_text, fallback_draft)
    data = {
        "draft": draft,
        "draft_raw_text": raw_text,
        "draft_clarifications": list(clarifications),
        "draft_attachments": list(attachments),
        "draft_scope": scope,
        "draft_can_post": can_post,
        "draft_token": uuid.uuid4().hex[:8],
    }
    await _show(bot, event, _draft_text(data), _draft_keyboard(data))
    bot.fsm.set_state(user_id, STATE_DRAFT_CONFIRM)
    bot.fsm.update_data(user_id, **data)
    return data


def _is_stale_draft(data: dict, payload: dict) -> bool:
    """Кнопка нажата на старом предпросмотре.

    В VK предпросмотры не редактируются, поэтому у каждого черновика свой
    токен: старые кнопки не должны подтвердить/испортить новый черновик.
    Payload без токена считается актуальным — так проще тестам и старым
    клавиатурам, где токена ещё не было.
    """
    token = payload.get("draft")
    expected = data.get("draft_token")
    return bool(token and expected and token != expected)


async def _start_draft(
    bot,
    event,
    raw_text: str,
    clarifications: list[str],
    attachments: list[dict] | None = None,
    scope: str | None = None,
    fallback_draft: dict | None = None,
) -> None:
    """Разобрать свободный текст и показать предпросмотр (Шаг 28.2).

    Состояние выставляется только при успешном разборе: иначе после ошибки
    пользователь залип бы в подтверждении без черновика. Как и в TG,
    область по умолчанию — групповая для участника с правом публикации,
    иначе личная. При недоступности LLM открываем ручное заполнение.
    """
    user_id = _user_id(event)
    attachments = list(attachments or [])
    try:
        group = await api_client.get_my_group(user_id, platform="vk")
    except ApiError as error:
        _log_error(error, "get_my_group")
        text, keyboard = _draft_error_text(error)
        await _show(bot, event, text, keyboard)
        return
    except httpx.HTTPError as error:
        _log_error(error, "get_my_group")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return

    can_post = bool(group and group.get("can_post"))
    if scope is None:
        scope = "group" if can_post else "personal"
    elif not can_post:
        scope = "personal"

    try:
        draft = await api_client.draft_homework(
            user_id,
            raw_text,
            clarifications,
            scope=scope,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code >= 500:
            _log_error(error, "draft_homework")
            await _start_manual_draft(
                bot,
                event,
                raw_text,
                clarifications,
                attachments,
                scope,
                can_post,
                fallback_draft=fallback_draft,
            )
            return
        _log_error(error, "draft_homework")
        text, keyboard = _draft_error_text(error)
        await _show(bot, event, text, keyboard)
        return
    except httpx.HTTPError as error:
        _log_error(error, "draft_homework")
        await _start_manual_draft(
            bot,
            event,
            raw_text,
            clarifications,
            attachments,
            scope,
            can_post,
            fallback_draft=fallback_draft,
        )
        return

    data = {
        "draft": draft,
        "draft_raw_text": raw_text,
        "draft_clarifications": list(clarifications),
        "draft_attachments": attachments,
        "draft_scope": scope,
        "draft_can_post": can_post,
        "draft_token": uuid.uuid4().hex[:8],
    }
    # Отправляем до записи состояния: падение отправки не должно оставить
    # пользователя в подтверждении без предпросмотра.
    await _show(bot, event, _draft_text(data), _draft_keyboard(data))
    bot.fsm.set_state(user_id, STATE_DRAFT_CONFIRM)
    bot.fsm.update_data(user_id, **data)


async def handle_free_text(bot, message) -> bool:
    """Любой текст вне FSM — новое задание свободным текстом."""
    if bot.fsm.get_state(message.user_id) is not None:
        return False
    text = (message.text or "").strip()
    from vk_bot.keyboards import MAIN_MENU_BUTTONS

    if not text or text.startswith("/") or text in MAIN_MENU_BUTTONS:
        return False
    await _start_draft(bot, message, text, [])
    return True


async def handle_free_media(bot, message) -> bool:
    """Фото/файл с подписью вне FSM — новое задание с вложением.

    В VK подпись приходит тем же полем `text`, что и обычный текст. Без
    подписи разбирать нечего — просим её, как в TG.
    """
    if bot.fsm.get_state(message.user_id) is not None:
        return False
    incoming_list = media.extract_attachments(message.raw)
    if not incoming_list:
        return False
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        await bot.send(_peer_id(message), ATTACHMENT_CAPTION_PROMPT_TEXT)
        return True

    attachments: list[dict] = []
    for incoming in incoming_list:
        if len(attachments) >= MAX_ATTACHMENTS:
            break
        try:
            attachments.append(await media.download_attachment(bot.api, incoming))
        except media.AttachmentTooLarge:
            await bot.send(
                _peer_id(message), "Файл слишком большой (максимум 10 МБ)."
            )
        except httpx.HTTPError as error:
            _log_error(error, "download_attachment")
            await bot.send(_peer_id(message), SERVICE_UNAVAILABLE_TEXT)
    if not attachments:
        return True
    await _start_draft(bot, message, text, [], attachments=attachments)
    return True


async def _add_draft_attachment(bot, message) -> None:
    """Добавить фото/файл к уже показанному черновику."""
    user_id = _user_id(message)
    data = bot.fsm.get_data(user_id)
    if data.get("draft") is None:
        await bot.send(_peer_id(message), STALE_DRAFT_TEXT)
        return
    attachments = list(data.get("draft_attachments") or [])
    added = 0
    for incoming in media.extract_attachments(message.raw):
        if len(attachments) >= MAX_ATTACHMENTS:
            await bot.send(
                _peer_id(message),
                "К одному заданию можно прикрепить не больше 5 файлов.",
            )
            break
        try:
            payload = await media.download_attachment(bot.api, incoming)
        except media.AttachmentTooLarge:
            await bot.send(
                _peer_id(message), "Файл слишком большой (максимум 10 МБ)."
            )
            continue
        except httpx.HTTPError as error:
            _log_error(error, "download_attachment")
            await bot.send(_peer_id(message), SERVICE_UNAVAILABLE_TEXT)
            continue
        attachments.append(payload)
        added += 1
    if added == 0:
        return
    # Новый предпросмотр получает новый токен: кнопки старого станут stale.
    updated = bot.fsm.update_data(
        user_id,
        draft_attachments=attachments,
        draft_token=uuid.uuid4().hex[:8],
    )
    await bot.send(
        _peer_id(message), _draft_text(updated), keyboard=_draft_keyboard(updated)
    )


_DRAFT_COMMAND_ALIASES = {
    "homework.add.preview.confirm": "hw:draft_confirm",
    "homework.add.preview.duplicate.force": "hw:draft_confirm",
    "homework.add.preview.duplicate.skip": "hw:draft_dup_skip",
    "homework.add.preview.clarify": "hw:draft_clarify",
    "homework.add.preview.cancel": "hw:draft_cancel",
    "homework.add.preview.scope": "hw:draft_scope",
    "homework.add.manual.subject": "hw:manual_subject",
    "homework.add.manual.description": "hw:manual_description",
    "homework.add.manual.deadline": "hw:manual_deadline",
    "homework.add.manual.deadline.none": "hw:manual_deadline_none",
}


async def _handle_draft_callback(bot, callback, command: str, payload: dict):
    """Подтверждение, уточнение, отмена, дубликат и ручное заполнение."""
    command = _DRAFT_COMMAND_ALIASES.get(command, command)
    user_id = _user_id(callback)
    data = bot.fsm.get_data(user_id)
    draft = data.get("draft")
    raw_text = data.get("draft_raw_text")
    if draft is None or raw_text is None or _is_stale_draft(data, payload):
        if command == "hw:draft_cancel":
            # «Отмена» на приглашении «➕ Добавить»: черновика ещё нет.
            bot.fsm.clear(user_id)
            await _show_list(bot, callback)
            return None
        return {"type": "show_snackbar", "text": STALE_DRAFT_TEXT}

    from vk_bot.keyboards import homework_manual_cancel_keyboard

    if command == "hw:draft_confirm":
        if draft.get("manual") and not (draft.get("description") or "").strip():
            return {
                "type": "show_snackbar",
                "text": HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT,
            }
        scope = data.get("draft_scope") or "group"
        try:
            result = await api_client.save_homework(
                user_id,
                raw_text,
                draft.get("subject"),
                draft.get("description"),
                draft.get("deadline"),
                None if draft.get("is_duplicate") else draft.get("duplicate_of_id"),
                attachments=list(data.get("draft_attachments") or []),
                deadline_from_schedule=bool(draft.get("deadline_from_schedule")),
                scope=scope,
                platform="vk",
            )
        except ApiError as error:
            _log_error(error, "save_homework")
            text, keyboard = _draft_error_text(error)
            if keyboard is not None:
                await _show(bot, callback, text, keyboard)
            # Состояние не сбрасываем: предпросмотр остаётся, можно повторить.
            return {"type": "show_snackbar", "text": text}
        except httpx.HTTPError as error:
            _log_error(error, "save_homework")
            return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
        bot.fsm.clear(user_id)
        # После сохранения — карточка нового задания (раздел 2.2).
        await _show_card(bot, callback, result)
        return None

    if command == "hw:draft_clarify":
        clarifications = list(data.get("draft_clarifications") or [])
        if len(clarifications) >= MAX_CLARIFICATION_ROUNDS:
            # Лимит исчерпан: переходим к ручному заполнению, а не крутим
            # уточнения бесконечно.
            await _start_manual_draft(
                bot,
                callback,
                raw_text,
                clarifications,
                list(data.get("draft_attachments") or []),
                data.get("draft_scope") or "group",
                bool(data.get("draft_can_post")),
                fallback_draft=draft,
            )
            return None
        bot.fsm.set_state(user_id, STATE_DRAFT_CLARIFY)
        from vk_bot.keyboards import cancel_keyboard

        await bot.send(
            _peer_id(callback),
            CLARIFICATION_PROMPT_TEXT,
            keyboard=cancel_keyboard(),
        )
        return None

    if command in ("hw:draft_dup_skip", "hw:draft_cancel"):
        bot.fsm.clear(user_id)
        await _show_list(bot, callback)
        return None

    if command == "hw:draft_scope":
        if not data.get("draft_can_post"):
            return {
                "type": "show_snackbar",
                "text": "Нет права публикации — доступно личное задание",
            }
        current = data.get("draft_scope") or "group"
        scope = "personal" if current == "group" else "group"
        updated = bot.fsm.update_data(user_id, draft_scope=scope)
        await _show(bot, callback, _draft_text(updated), _draft_keyboard(updated))
        return None

    if command == "hw:manual_subject":
        bot.fsm.set_state(user_id, STATE_MANUAL_SUBJECT)
        await bot.send(
            _peer_id(callback),
            HOMEWORK_MANUAL_SUBJECT_PROMPT,
            keyboard=homework_manual_cancel_keyboard(),
        )
        return None

    if command == "hw:manual_description":
        bot.fsm.set_state(user_id, STATE_MANUAL_DESCRIPTION)
        await bot.send(
            _peer_id(callback),
            HOMEWORK_MANUAL_DESCRIPTION_PROMPT,
            keyboard=homework_manual_cancel_keyboard(),
        )
        return None

    if command == "hw:manual_deadline":
        bot.fsm.set_state(user_id, STATE_MANUAL_DEADLINE)
        await bot.send(
            _peer_id(callback),
            HOMEWORK_MANUAL_DEADLINE_PROMPT,
            keyboard=homework_manual_cancel_keyboard(),
        )
        return None

    if command == "hw:manual_deadline_none":
        updated_draft = dict(draft)
        updated_draft["deadline"] = None
        updated_draft["deadline_from_schedule"] = False
        updated = bot.fsm.update_data(user_id, draft=updated_draft)
        await _show(bot, callback, _draft_text(updated), _draft_keyboard(updated))
        return None

    return None


# --- список ---


async def handle_homework(bot, event) -> None:
    """Открыть список актуальных заданий."""
    await _show_list(bot, event)


async def _show_list(
    bot,
    event,
    *,
    page: int = 0,
    include_archived: bool = False,
    sort_by: str = "deadline",
) -> None:
    if sort_by not in ("subject", "deadline"):
        sort_by = "deadline"
    user_id = _user_id(event)
    try:
        items = await api_client.list_homework(
            user_id,
            include_archived,
            sort_by=sort_by,
            platform="vk",
        )
    except ApiError as error:
        if error.status_code == 400:
            # Бэкенд не нашёл группу: показываем онбординг, а не ошибку.
            await _onboarding(bot, event)
            return
        _log_error(error, "list_homework")
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "list_homework")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await _onboarding(bot, event)
        return

    text = formatting.format_homework_list(
        items,
        user_id,
        page=page,
        include_archived=include_archived,
        sort_by=sort_by,
    )
    from vk_bot.keyboards import homework_list_keyboard

    keyboard = homework_list_keyboard(
        items,
        user_id=user_id,
        page=page,
        include_archived=include_archived,
        sort_by=sort_by,
        source="list",
    )
    await _show(bot, event, text, keyboard)


async def handle_search(bot, event, query: str | None = None) -> None:
    """Поиск: с аргументом — сразу, без — ждём текст."""
    user_id = _user_id(event)
    if query is None:
        bot.fsm.clear(user_id)
        bot.fsm.set_state(user_id, STATE_SEARCH)
        from vk_bot.keyboards import search_cancel_keyboard

        await _show(
            bot,
            event,
            formatting.format_search_prompt(),
            search_cancel_keyboard(),
        )
        return
    await _send_search_results(bot, event, query)


async def _send_search_results(
    bot, event, query: str, *, page: int = 0
) -> None:
    user_id = _user_id(event)
    text = (query or "").strip()
    if not text:
        await _show(bot, event, SEARCH_EMPTY_QUERY_TEXT)
        return
    # Запрос храним в FSM: карточка из результатов должна вернуть «Назад»
    # в те же результаты, а callback запрос не несёт.
    bot.fsm.update_data(user_id, search_query=text)
    try:
        items = await api_client.search_homework(user_id, text, platform="vk")
    except ApiError as error:
        _log_error(error, "search_homework")
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "search_homework")
        await _show(bot, event, SERVICE_UNAVAILABLE_TEXT)
        return
    if items is None:
        await _onboarding(bot, event)
        return
    from vk_bot.keyboards import homework_list_keyboard

    await _show(
        bot,
        event,
        formatting.format_search_results(items, user_id, text, page=page),
        homework_list_keyboard(
            items,
            user_id=user_id,
            page=page,
            include_archived=False,
            sort_by="subject",
            show_controls=False,
            source="search",
        ),
    )


# --- карточка задания ---


async def _load_item(user_id: int, homework_id: int) -> dict | None:
    try:
        return await api_client.get_homework(user_id, homework_id, platform="vk")
    except ApiError as error:
        _log_error(error, "get_homework")
    except httpx.HTTPError as error:
        _log_error(error, "get_homework")
    return None


async def _show_card(
    bot,
    event,
    item: dict,
    *,
    archive: int = 0,
    sort_by: str = "deadline",
    page: int = 0,
    source: str = "list",
) -> None:
    from vk_bot.keyboards import homework_card_keyboard

    await _show(
        bot,
        event,
        formatting.format_homework_card(item, _user_id(event)),
        homework_card_keyboard(
            item,
            user_id=_user_id(event),
            archive=archive,
            sort_by=sort_by,
            page=page,
            source=source,
        ),
    )


async def _card_from_payload(bot, event, payload: dict) -> None:
    homework_id = int(payload.get("id") or 0)
    item = await _load_item(_user_id(event), homework_id)
    if item is None:
        await _show(bot, event, STALE_TEXT)
        return
    source = str(payload.get("source") or "list")
    await _show_card(
        bot,
        event,
        item,
        archive=int(payload.get("archive") or 0),
        sort_by=str(payload.get("sort") or "deadline"),
        page=int(payload.get("page") or 0),
        source="search" if source == "search" else "list",
    )


async def _toggle(bot, event, payload: dict) -> dict | None:
    homework_id = int(payload.get("id") or 0)
    try:
        result = await api_client.toggle_completion(
            homework_id, _user_id(event), platform="vk"
        )
    except ApiError as error:
        _log_error(error, "toggle_completion")
        return {"type": "show_snackbar", "text": "Не удалось обновить отметку"}
    except httpx.HTTPError as error:
        _log_error(error, "toggle_completion")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
    completed = bool(result.get("completed"))
    if str(payload.get("view") or "list") == "card":
        await _card_from_payload(bot, event, payload)
    else:
        await _show_list(
            bot,
            event,
            page=int(payload.get("page") or 0),
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "deadline"),
        )
    return {
        "type": "show_snackbar",
        "text": "Отмечено ✅" if completed else "Отметка снята",
    }


async def _send_files(bot, event, payload: dict) -> dict | None:
    homework_id = int(payload.get("id") or 0)
    item = await _load_item(_user_id(event), homework_id)
    if item is None:
        return {"type": "show_snackbar", "text": STALE_TEXT}
    attachments = item.get("attachments") or []
    if not attachments:
        return {"type": "show_snackbar", "text": "Вложений нет"}
    sent = 0
    for attachment in attachments:
        try:
            downloaded = await api_client.download_attachment(
                _user_id(event), int(attachment["id"]), platform="vk"
            )
        except (ApiError, httpx.HTTPError) as error:
            _log_error(error, "download_attachment")
            continue
        if downloaded is None:
            continue
        data, mime_type = downloaded
        try:
            uploaded = await media.send_attachment(
                bot.api,
                _peer_id(event),
                data,
                filename=f"attachment_{attachment['id']}",
                mime_type=mime_type,
                file_type=attachment.get("file_type"),
            )
            await bot.send(
                _peer_id(event),
                "📎 Файл задания",
                attachment=uploaded,
            )
            sent += 1
        except Exception as error:  # noqa: BLE001 — один файл не рвёт остальные
            logger.warning(
                "Cannot send attachment %s to VK: %s", attachment.get("id"), error
            )
    if sent == 0:
        return {"type": "show_snackbar", "text": "Файлы недоступны в VK"}
    return None


# --- ближайшая пара по расписанию ---


def _next_schedule_date(entries: list[dict], subject: str | None) -> date | None:
    """Ближайшая дата пары этого предмета (сегодня — тоже кандидат)."""
    if not subject:
        return None
    key = subject.strip().casefold()
    today = date.today()
    best: date | None = None
    for entry in entries:
        if (entry.get("subject") or "").strip().casefold() != key:
            continue
        try:
            weekday = int(entry.get("weekday"))
        except (TypeError, ValueError):
            continue
        days_ahead = (weekday - today.weekday()) % 7
        candidate = today + timedelta(days=days_ahead)
        if best is None or candidate < best:
            best = candidate
    return best


# --- правка ---


async def _show_edit(bot, event, item: dict) -> None:
    from vk_bot.keyboards import homework_edit_keyboard

    await _show(
        bot,
        event,
        formatting.format_homework_edit_menu(item, _user_id(event)),
        homework_edit_keyboard(item),
    )


async def _fetch_editable(bot, event, homework_id: int) -> dict | None:
    item = await _load_item(_user_id(event), homework_id)
    if item is None:
        await _show(bot, event, STALE_TEXT)
        return None
    if not item.get("can_edit"):
        await _show(bot, event, "У вас нет права менять это задание.")
        return None
    return item


async def _patch_and_show(bot, event, homework_id: int, fields: dict) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    context = data.get("edit_context")
    try:
        item = await api_client.update_homework(
            user_id, homework_id, fields, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "update_homework")
        if error.status_code in (403, 404):
            bot.fsm.clear(user_id)
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "update_homework")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
    bot.fsm.clear(user_id)
    if context is not None:
        await _show_card(
            bot,
            event,
            item,
            archive=int(context.get("archive") or 0),
            sort_by=str(context.get("sort_by") or "deadline"),
            page=int(context.get("page") or 0),
            source=str(context.get("source") or "list"),
        )
    else:
        await _show_edit(bot, event, item)
    return {"type": "show_snackbar", "text": "Сохранено"}


def _edit_context(payload: dict) -> dict:
    return {
        "archive": int(payload.get("archive") or 0),
        "sort_by": str(payload.get("sort") or "deadline"),
        "page": int(payload.get("page") or 0),
        "source": str(payload.get("source") or "list"),
    }


def _edit_token() -> str:
    return uuid.uuid4().hex[:8]


async def _show_edit_prompt(bot, event, item: dict, data: dict) -> None:
    from vk_bot.keyboards import homework_edit_prompt_keyboard

    token = data.get("edit_token") or _edit_token()
    await _show(
        bot,
        event,
        formatting.format_homework_edit_prompt(),
        homework_edit_prompt_keyboard(int(item["id"]), token),
    )
    bot.fsm.update_data(_user_id(event), edit_token=token)


async def _start_edit(bot, event, item: dict, payload: dict) -> None:
    user_id = _user_id(event)
    bot.fsm.clear(user_id)
    data = {
        "edit_homework_id": int(item["id"]),
        "edit_context": _edit_context(payload),
        "edit_token": _edit_token(),
        "edit_raw_text": None,
        "edit_clarifications": [],
        "edit_draft": None,
    }
    bot.fsm.set_state(user_id, STATE_EDIT_TEXT)
    bot.fsm.update_data(user_id, **data)
    await _show_edit_prompt(bot, event, item, data)


def _is_stale_edit(data: dict, payload: dict) -> bool:
    token = payload.get("token")
    expected = data.get("edit_token")
    return bool(token and expected and token != expected)


def _edit_patch_from_fields(fields: list[dict]) -> dict:
    after = {entry.get("field"): entry.get("after") for entry in fields}
    patch: dict = {}
    if "subject" in after:
        patch["subject"] = after["subject"]
    if "description" in after:
        patch["description"] = after["description"]
    from_schedule = after.get("deadline_from_schedule")
    if from_schedule is True:
        patch["deadline_from_schedule"] = True
        return patch
    if "deadline" in after:
        patch["deadline"] = after["deadline"]
    if "deadline_from_schedule" in after:
        patch["deadline_from_schedule"] = bool(from_schedule)
    return patch


async def _show_edit_manual_fallback(bot, event, item: dict) -> None:
    from vk_bot.keyboards import homework_edit_manual_keyboard

    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    token = data.get("edit_token") or _edit_token()
    bot.fsm.set_state(user_id, STATE_EDIT_MANUAL)
    bot.fsm.update_data(
        user_id,
        edit_homework_id=int(item["id"]),
        edit_token=token,
        edit_draft=None,
    )
    await _show(
        bot,
        event,
        formatting.format_homework_edit_manual_fallback(item),
        homework_edit_manual_keyboard(int(item["id"]), token),
    )


def _stale_edit_screen() -> dict:
    from vk_bot.keyboards import empty_inline_keyboard

    return empty_inline_keyboard()


async def _handle_stale_edit(bot, event) -> dict | None:
    return {"type": "show_snackbar", "text": HOMEWORK_EDIT_STALE_PREVIEW_TEXT}


async def _start_edit_draft(
    bot, event, raw_text: str, clarifications: list[str]
) -> None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    homework_id = int(data.get("edit_homework_id") or 0)
    if not homework_id:
        bot.fsm.clear(user_id)
        return
    try:
        draft = await api_client.draft_homework_edit(
            user_id, homework_id, raw_text, clarifications, platform="vk"
        )
    except ApiError as error:
        if error.status_code >= 500:
            _log_error(error, "draft_homework_edit")
            item = await _load_item(user_id, homework_id)
            if item is not None:
                await _show_edit_manual_fallback(bot, event, item)
            return
        bot.fsm.clear(user_id)
        await _show(bot, event, _api_error_text(error))
        return
    except httpx.HTTPError as error:
        _log_error(error, "draft_homework_edit")
        item = await _load_item(user_id, homework_id)
        if item is not None:
            await _show_edit_manual_fallback(bot, event, item)
        return

    from vk_bot.keyboards import (
        homework_edit_clarification_keyboard,
        homework_edit_preview_keyboard,
    )

    token = data.get("edit_token") or _edit_token()
    if draft.get("needs_clarification"):
        if len(clarifications) >= MAX_EDIT_CLARIFICATION_ROUNDS:
            item = await _load_item(user_id, homework_id)
            if item is not None:
                await _show_edit_manual_fallback(bot, event, item)
            return
        bot.fsm.set_state(user_id, STATE_EDIT_CLARIFY)
        bot.fsm.update_data(
            user_id,
            edit_raw_text=raw_text,
            edit_clarifications=list(clarifications),
            edit_draft=draft,
            edit_token=token,
        )
        await _show(
            bot,
            event,
            formatting.format_homework_edit_clarification(draft),
            homework_edit_clarification_keyboard(homework_id, token),
        )
        return

    bot.fsm.set_state(user_id, STATE_EDIT_PREVIEW)
    bot.fsm.update_data(
        user_id,
        edit_raw_text=raw_text,
        edit_clarifications=list(clarifications),
        edit_draft=draft,
        edit_token=token,
    )
    await _show(
        bot,
        event,
        formatting.format_homework_edit_preview(draft),
        homework_edit_preview_keyboard(
            homework_id, token, has_changes=bool(draft.get("has_changes"))
        ),
    )


async def _apply_edit_draft(bot, event, payload: dict) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    draft = data.get("edit_draft")
    if draft is None or _is_stale_edit(data, payload):
        return await _handle_stale_edit(bot, event)
    patch = _edit_patch_from_fields(list(draft.get("fields") or []))
    if not patch:
        return await _handle_stale_edit(bot, event)
    homework_id = int(data.get("edit_homework_id") or 0)
    try:
        item = await api_client.update_homework(
            user_id, homework_id, patch, platform="vk"
        )
    except ApiError as error:
        _log_error(error, "update_homework")
        if error.status_code in (403, 404):
            bot.fsm.clear(user_id)
        return {"type": "show_snackbar", "text": _api_error_text(error)}
    except httpx.HTTPError as error:
        _log_error(error, "update_homework")
        return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}

    context = data.get("edit_context") or {}
    bot.fsm.clear(user_id)
    await _show_card(
        bot,
        event,
        item,
        archive=int(context.get("archive") or 0),
        sort_by=str(context.get("sort_by") or "deadline"),
        page=int(context.get("page") or 0),
        source=str(context.get("source") or "list"),
    )
    return {"type": "show_snackbar", "text": HOMEWORK_EDIT_APPLIED_TEXT}


async def _clarify_edit_draft(bot, event, payload: dict) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    if data.get("edit_draft") is None or _is_stale_edit(data, payload):
        return await _handle_stale_edit(bot, event)
    clarifications = list(data.get("edit_clarifications") or [])
    if len(clarifications) >= MAX_EDIT_CLARIFICATION_ROUNDS:
        item = await _load_item(user_id, int(data.get("edit_homework_id") or 0))
        if item is not None:
            await _show_edit_manual_fallback(bot, event, item)
        return None
    from vk_bot.keyboards import homework_edit_clarification_keyboard

    bot.fsm.set_state(user_id, STATE_EDIT_CLARIFY)
    await _show(
        bot,
        event,
        formatting.format_homework_edit_clarification(
            data.get("edit_draft") or {}
        ),
        homework_edit_clarification_keyboard(
            int(data.get("edit_homework_id") or 0), str(data.get("edit_token"))
        ),
    )
    return None


async def _back_to_edit_prompt(bot, event, payload: dict) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    homework_id = int(data.get("edit_homework_id") or 0)
    if not homework_id:
        bot.fsm.clear(user_id)
        await _show_list(bot, event)
        return None
    bot.fsm.set_state(user_id, STATE_EDIT_TEXT)
    bot.fsm.update_data(
        user_id,
        edit_raw_text=None,
        edit_clarifications=[],
        edit_draft=None,
    )
    item = await _load_item(user_id, homework_id)
    if item is not None:
        await _show_edit_prompt(bot, event, item, bot.fsm.get_data(user_id))
    return None


async def _cancel_edit(bot, event, payload: dict) -> dict | None:
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    context = data.get("edit_context") or {}
    homework_id = int(data.get("edit_homework_id") or 0)
    bot.fsm.clear(user_id)
    if not homework_id:
        await _show_list(bot, event)
        return None
    item = await _load_item(user_id, homework_id)
    if item is not None:
        await _show_card(
            bot,
            event,
            item,
            archive=int(context.get("archive") or 0),
            sort_by=str(context.get("sort_by") or "deadline"),
            page=int(context.get("page") or 0),
            source=str(context.get("source") or "list"),
        )
    return None


async def _cancel_edit_step(bot, event, payload: dict) -> None:
    """«❌ Отмена» шага правки: на родительский экран, а не в главное меню.

    Из карточки возвращаемся в неё с сохранённым контекстом списка, из
    меню/fallback правки — в меню правки. Так же ведёт себя TG (Шаг 29.15).
    """
    user_id = _user_id(event)
    data = bot.fsm.get_data(user_id)
    homework_id = int(
        data.get("edit_homework_id") or payload.get("id") or 0
    )
    context = data.get("attachments_context") or data.get("edit_context")
    bot.fsm.clear(user_id)
    if homework_id:
        item = await _load_item(user_id, homework_id)
    else:
        item = None
    if item is None:
        await _show_list(bot, event)
        return
    if context:
        await _show_card(
            bot,
            event,
            item,
            archive=int(context.get("archive") or 0),
            sort_by=str(context.get("sort_by") or "deadline"),
            page=int(context.get("page") or 0),
            source=str(context.get("source") or "list"),
        )
        return
    await _show_edit(bot, event, item)


async def _show_deadline_menu(bot, event, item: dict) -> None:
    from vk_bot.keyboards import homework_deadline_keyboard

    entries: list[dict] = []
    try:
        entries = (
            await api_client.list_schedule(
                _user_id(event), scope="effective", platform="vk"
            )
            or []
        )
    except (ApiError, httpx.HTTPError) as error:
        _log_error(error, "list_schedule")
    has_schedule_date = (
        _next_schedule_date(entries, item.get("subject")) is not None
    )
    await _show(
        bot,
        event,
        formatting.format_homework_deadline_menu(item),
        homework_deadline_keyboard(item, has_schedule_date=has_schedule_date),
    )


async def _show_attachments(
    bot,
    event,
    item: dict,
    *,
    from_card: bool = False,
    archive: int = 0,
    sort_by: str = "deadline",
    page: int = 0,
    source: str = "list",
) -> None:
    from vk_bot.keyboards import homework_attachments_keyboard

    await _show(
        bot,
        event,
        formatting.format_homework_attachments_screen(item),
        homework_attachments_keyboard(
            item,
            from_card=from_card,
            archive=archive,
            sort_by=sort_by,
            page=page,
            source=source,
        ),
    )


async def _add_attachment_to_item(
    bot,
    message,
    homework_id: int,
    *,
    from_card: bool = False,
    context: dict | None = None,
) -> None:
    """Добавить вложения сообщения к существующему заданию.

    `context` — сохранённый контекст списка для экрана, открытого из
    карточки: без него «Назад» после загрузки терял страницу и сортировку.
    """
    incoming_list = media.extract_attachments(message.raw)
    if not incoming_list:
        await bot.send(_peer_id(message), "Принимаю только фото и файлы.")
        return
    user_id = _user_id(message)
    item = await _load_item(user_id, homework_id)
    if item is None:
        await bot.send(_peer_id(message), STALE_TEXT)
        bot.fsm.clear(user_id)
        return
    added = 0
    for incoming in incoming_list:
        if len(item.get("attachments") or []) + added >= MAX_ATTACHMENTS:
            await bot.send(
                _peer_id(message),
                "К заданию можно прикрепить не больше 5 файлов.",
            )
            break
        try:
            payload = await media.download_attachment(bot.api, incoming)
        except media.AttachmentTooLarge:
            await bot.send(
                _peer_id(message), "Файл слишком большой (максимум 10 МБ)."
            )
            continue
        except httpx.HTTPError as error:
            _log_error(error, "download_attachment")
            await bot.send(_peer_id(message), SERVICE_UNAVAILABLE_TEXT)
            continue
        try:
            await api_client.add_attachment(
                user_id, homework_id, payload, platform="vk"
            )
            added += 1
        except (ApiError, httpx.HTTPError) as error:
            _log_error(error, "add_attachment")
            await bot.send(
                _peer_id(message),
                _api_error_text(error)
                if isinstance(error, ApiError)
                else SERVICE_UNAVAILABLE_TEXT,
            )
    if added == 0:
        return
    bot.fsm.clear(user_id)
    refreshed = await _load_item(user_id, homework_id) or item
    from vk_bot.keyboards import homework_attachments_keyboard

    context = context or {}
    await bot.send(_peer_id(message), "✅ Файл добавлен" if added == 1 else "✅ Файлы добавлены")
    await bot.send(
        _peer_id(message),
        formatting.format_homework_attachments_screen(refreshed),
        keyboard=homework_attachments_keyboard(
            refreshed,
            from_card=from_card,
            archive=int(context.get("archive") or 0),
            sort_by=str(context.get("sort_by") or "deadline"),
            page=int(context.get("page") or 0),
            source=str(context.get("source") or "list"),
        ),
    )


# --- обработчики callback ---


async def handle_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")
    payload = callback.payload
    user_id = _user_id(callback)

    if command.startswith("hw:draft_") or (
        command.startswith("homework.add.") and command != "homework.add.start"
    ):
        return await _handle_draft_callback(bot, callback, command, payload)

    if command == "hw:list":
        await _show_list(
            bot,
            callback,
            page=int(payload.get("page") or 0),
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "deadline"),
        )
        return None

    if command == "hw:archive":
        await _show_list(
            bot,
            callback,
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "deadline"),
        )
        return None

    if command in {"hw:add", "homework.add.start"}:
        bot.fsm.clear(user_id)
        from vk_bot.keyboards import homework_add_prompt_keyboard

        await _show(
            bot,
            callback,
            HOMEWORK_ADD_PROMPT_TEXT,
            homework_add_prompt_keyboard(),
        )
        return None

    if command == "hw:back":
        source = str(payload.get("source") or "list")
        if source == "search":
            query = bot.fsm.get_data(user_id).get("search_query")
            if query:
                await _send_search_results(
                    bot, callback, str(query), page=int(payload.get("page") or 0)
                )
                return None
        await _show_list(
            bot,
            callback,
            page=int(payload.get("page") or 0),
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "deadline"),
        )
        return None

    if command in ("search:new", "search:cancel"):
        bot.fsm.clear(user_id)
        if command == "search:cancel":
            await _send_menu(bot, callback, MENU_HINT_TEXT)
            return None
        bot.fsm.set_state(user_id, STATE_SEARCH)
        from vk_bot.keyboards import search_cancel_keyboard

        await _show(
            bot,
            callback,
            formatting.format_search_prompt(),
            search_cancel_keyboard(),
        )
        return None

    if command == "search:back":
        bot.fsm.set_state(user_id, STATE_SEARCH)
        from vk_bot.keyboards import search_cancel_keyboard

        await _show(
            bot,
            callback,
            formatting.format_search_prompt(),
            search_cancel_keyboard(),
        )
        return None

    if command == "search:page":
        query = bot.fsm.get_data(user_id).get("search_query")
        if query:
            await _send_search_results(
                bot, callback, str(query), page=int(payload.get("page") or 0)
            )
        return None

    if command == "hw:sort":
        await _show_list(
            bot,
            callback,
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "subject"),
        )
        return None

    if command == "hw:card":
        await _card_from_payload(bot, callback, payload)
        return None

    if command == "hw:toggle":
        return await _toggle(bot, callback, payload)

    if command == "hw:files":
        item = await _load_item(user_id, int(payload.get("id") or 0))
        if item is None:
            return {"type": "show_snackbar", "text": STALE_TEXT}
        snackbar = await _send_files(bot, callback, payload)
        await _show_attachments(
            bot,
            callback,
            item,
            from_card=True,
            archive=int(payload.get("archive") or 0),
            sort_by=str(payload.get("sort") or "deadline"),
            page=int(payload.get("page") or 0),
            source=str(payload.get("source") or "list"),
        )
        return snackbar

    if command == "hw:files_back":
        await _card_from_payload(bot, callback, payload)
        return None

    if command == "hw:files_del":
        item = await _fetch_editable(bot, callback, int(payload.get("id") or 0))
        if item is None:
            return None
        try:
            await api_client.delete_attachment(
                user_id, int(payload.get("att") or 0), platform="vk"
            )
        except ApiError as error:
            _log_error(error, "delete_attachment")
            return {"type": "show_snackbar", "text": _api_error_text(error)}
        except httpx.HTTPError as error:
            _log_error(error, "delete_attachment")
            return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
        refreshed = await _load_item(user_id, int(item["id"]))
        if refreshed is not None:
            await _show_attachments(
                bot,
                callback,
                refreshed,
                from_card=True,
                archive=int(payload.get("archive") or 0),
                sort_by=str(payload.get("sort") or "deadline"),
                page=int(payload.get("page") or 0),
                source=str(payload.get("source") or "list"),
            )
        return {"type": "show_snackbar", "text": "Вложение удалено"}

    if command == "hw:files_add":
        item = await _fetch_editable(bot, callback, int(payload.get("id") or 0))
        if item is None:
            return None
        if len(item.get("attachments") or []) >= MAX_ATTACHMENTS:
            return {
                "type": "show_snackbar",
                "text": "К заданию можно прикрепить не больше 5 файлов.",
            }
        bot.fsm.set_state(user_id, STATE_EDIT_ATTACHMENT)
        bot.fsm.update_data(
            user_id,
            edit_homework_id=int(item["id"]),
            attachments_from_card=True,
            attachments_context={
                "archive": int(payload.get("archive") or 0),
                "sort_by": str(payload.get("sort") or "deadline"),
                "page": int(payload.get("page") or 0),
                "source": str(payload.get("source") or "list"),
            },
        )
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot,
            callback,
            EDIT_ATTACHMENT_PROMPT,
            homework_edit_cancel_keyboard(int(item["id"])),
        )
        return None

    if command == "hw:search_cancel":
        bot.fsm.clear(user_id)
        await _send_menu(bot, callback, MENU_HINT_TEXT)
        return None

    if command == "hw:edit_cancel":
        return await _cancel_edit_step(bot, callback, payload)

    homework_id = int(payload.get("id") or 0)

    if command in ("hw:edit", "homework.edit.start"):
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _start_edit(bot, callback, item, payload)
        return None

    if command == "homework.edit.preview.apply":
        return await _apply_edit_draft(bot, callback, payload)

    if command == "homework.edit.preview.clarify":
        return await _clarify_edit_draft(bot, callback, payload)

    if command in ("homework.edit.preview.back", "hw:edit_back"):
        return await _back_to_edit_prompt(bot, callback, payload)

    if command == "homework.edit.preview.cancel":
        return await _cancel_edit(bot, callback, payload)

    if command == "homework.edit.manual":
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_edit_manual_fallback(bot, callback, item)
        return None

    if command in ("homework.edit.manual.subject", "hw:edit_subject"):
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        bot.fsm.set_state(user_id, STATE_EDIT_SUBJECT)
        bot.fsm.update_data(user_id, edit_homework_id=homework_id)
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_SUBJECT_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command in ("homework.edit.manual.description", "hw:edit_description"):
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        bot.fsm.set_state(user_id, STATE_EDIT_DESCRIPTION)
        bot.fsm.update_data(user_id, edit_homework_id=homework_id)
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_DESCRIPTION_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command in ("homework.edit.manual.deadline", "hw:edit_deadline"):
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_deadline_menu(bot, callback, item)
        return None

    if command in ("homework.edit.manual.deadline.none", "hw:edit_deadline_none"):
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        return await _patch_and_show(
            bot,
            callback,
            homework_id,
            {"deadline": None, "deadline_from_schedule": False},
        )

    if command == "hw:edit_back":
        bot.fsm.clear(user_id)
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_edit(bot, callback, item)
        return None

    if command == "hw:edit_subject":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        bot.fsm.set_state(user_id, STATE_EDIT_SUBJECT)
        bot.fsm.update_data(user_id, edit_homework_id=homework_id)
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_SUBJECT_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command == "hw:edit_subject_clear":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        return await _patch_and_show(
            bot, callback, homework_id, {"subject": None}
        )

    if command == "hw:edit_description":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        bot.fsm.set_state(user_id, STATE_EDIT_DESCRIPTION)
        bot.fsm.update_data(user_id, edit_homework_id=homework_id)
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_DESCRIPTION_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command == "hw:edit_deadline":
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_deadline_menu(bot, callback, item)
        return None

    if command == "hw:edit_deadline_sched":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        return await _patch_and_show(
            bot, callback, homework_id, {"deadline_from_schedule": True}
        )

    if command == "hw:edit_deadline_none":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        return await _patch_and_show(
            bot,
            callback,
            homework_id,
            {"deadline": None, "deadline_from_schedule": False},
        )

    if command == "hw:edit_deadline_input":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        bot.fsm.set_state(user_id, STATE_EDIT_DEADLINE)
        bot.fsm.update_data(user_id, edit_homework_id=homework_id)
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_DEADLINE_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command == "hw:edit_attachments":
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            bot.fsm.clear(user_id)
            await _show_attachments(bot, callback, item)
        return None

    if command == "hw:att_delete":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        attachment_id = int(payload.get("att") or 0)
        try:
            await api_client.delete_attachment(
                user_id, attachment_id, platform="vk"
            )
        except ApiError as error:
            _log_error(error, "delete_attachment")
            return {"type": "show_snackbar", "text": _api_error_text(error)}
        except httpx.HTTPError as error:
            _log_error(error, "delete_attachment")
            return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
        item = await _load_item(user_id, homework_id)
        if item is not None:
            await _show_attachments(bot, callback, item)
        return None

    if command == "hw:att_add":
        item = await _fetch_editable(bot, callback, homework_id)
        if item is None:
            return None
        if len(item.get("attachments") or []) >= MAX_ATTACHMENTS:
            return {
                "type": "show_snackbar",
                "text": "К заданию можно прикрепить не больше 5 файлов.",
            }
        bot.fsm.set_state(user_id, STATE_EDIT_ATTACHMENT)
        bot.fsm.update_data(
            user_id,
            edit_homework_id=homework_id,
            attachments_from_card=False,
            attachments_context=None,
        )
        from vk_bot.keyboards import homework_edit_cancel_keyboard

        await _show(
            bot, callback, EDIT_ATTACHMENT_PROMPT, homework_edit_cancel_keyboard(homework_id)
        )
        return None

    if command == "hw:delete":
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            from vk_bot.keyboards import homework_delete_keyboard

            await _show(
                bot,
                callback,
                formatting.format_homework_delete_confirm(item),
                homework_delete_keyboard(
                    homework_id,
                    archive=int(payload.get("archive") or 0),
                    sort_by=str(payload.get("sort") or "deadline"),
                    page=int(payload.get("page") or 0),
                    source=str(payload.get("source") or "list"),
                    with_context=True,
                ),
            )
        return None

    if command == "hw:delete_yes":
        if await _fetch_editable(bot, callback, homework_id) is None:
            return None
        try:
            await api_client.delete_homework(user_id, homework_id, platform="vk")
        except ApiError as error:
            _log_error(error, "delete_homework")
            return {"type": "show_snackbar", "text": _api_error_text(error)}
        except httpx.HTTPError as error:
            _log_error(error, "delete_homework")
            return {"type": "show_snackbar", "text": SERVICE_UNAVAILABLE_TEXT}
        bot.fsm.clear(user_id)
        await _show_list(
            bot,
            callback,
            page=int(payload.get("page") or 0),
            include_archived=bool(int(payload.get("archive") or 0)),
            sort_by=str(payload.get("sort") or "deadline"),
        )
        return {"type": "show_snackbar", "text": "Задание удалено"}

    if command == "hw:delete_no":
        if payload.get("source") is not None:
            await _card_from_payload(bot, callback, payload)
            return None
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_edit(bot, callback, item)
        return None

    if command == "hw:edit_cancel":
        bot.fsm.clear(user_id)
        item = await _fetch_editable(bot, callback, homework_id)
        if item is not None:
            await _show_edit(bot, callback, item)
        return None

    logger.info("Unknown VK homework callback: %s", command)
    return None


# --- текстовые и медиа-шаги FSM ---


async def handle_state_text(bot, message) -> bool:
    """Обработать текст в активном состоянии; True — событие использовано."""
    user_id = _user_id(message)
    state = bot.fsm.get_state(user_id)
    if state not in HOMEWORK_STATES:
        return False
    text = (message.text or "").strip()
    if state == STATE_SEARCH:
        # Состояние снимаем, данные с запросом не чистим: они нужны
        # карточке, чтобы «Назад» вернул в эти же результаты.
        bot.fsm.set_state(user_id, None)
        await _send_search_results(bot, message, text)
        return True
    if state == STATE_DRAFT_CLARIFY:
        if not text:
            from vk_bot.keyboards import cancel_keyboard

            await _show(
                bot, message, CLARIFICATION_PROMPT_TEXT, cancel_keyboard()
            )
            return True
        data = bot.fsm.get_data(user_id)
        raw_text = data.get("draft_raw_text")
        if raw_text is None:
            # Черновика в памяти нет — считаем текст новым заданием.
            bot.fsm.clear(user_id)
            await _start_draft(
                bot,
                message,
                text,
                [],
                attachments=data.get("draft_attachments") or [],
            )
            return True
        clarifications = [*(data.get("draft_clarifications") or []), text]
        await _start_draft(
            bot,
            message,
            raw_text,
            clarifications,
            attachments=data.get("draft_attachments") or [],
            scope=data.get("draft_scope"),
            fallback_draft=data.get("draft"),
        )
        return True
    if state in (STATE_MANUAL_SUBJECT, STATE_MANUAL_DESCRIPTION, STATE_MANUAL_DEADLINE):
        from vk_bot.keyboards import homework_manual_cancel_keyboard

        data = bot.fsm.get_data(user_id)
        draft = data.get("draft")
        if draft is None:
            bot.fsm.clear(user_id)
            return True
        updated = dict(draft)
        if state == STATE_MANUAL_SUBJECT:
            updated["subject"] = None if text in {"-", "—", "–"} else text
        elif state == STATE_MANUAL_DESCRIPTION:
            if not text:
                await bot.send(
                    _peer_id(message),
                    HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT,
                    keyboard=homework_manual_cancel_keyboard(),
                )
                return True
            updated["description"] = text
        else:
            parsed = formatting.parse_deadline_input(text)
            if parsed is None:
                await bot.send(
                    _peer_id(message),
                    HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT,
                    keyboard=homework_manual_cancel_keyboard(),
                )
                return True
            updated["deadline"] = parsed.isoformat()
            updated["deadline_from_schedule"] = False
        bot.fsm.set_state(user_id, STATE_DRAFT_CONFIRM)
        data = bot.fsm.update_data(user_id, draft=updated)
        await bot.send(
            _peer_id(message),
            _draft_text(data),
            keyboard=_draft_keyboard(data),
        )
        return True
    if state == STATE_DRAFT_CONFIRM:
        # В TG текст в этом состоянии игнорируется (кроме медиа): черновик
        # подтверждают кнопкой. Повторный разбор молча не заменяем.
        return True
    if state in (STATE_EDIT_PREVIEW, STATE_EDIT_MANUAL):
        await _show(bot, message, "Выберите действие кнопкой ниже.")
        return True
    if state == STATE_EDIT_TEXT:
        if not text:
            return True
        await _start_edit_draft(bot, message, text, [])
        return True
    if state == STATE_EDIT_CLARIFY:
        if not text:
            return True
        data = bot.fsm.get_data(user_id)
        raw_text = data.get("edit_raw_text")
        if raw_text is None:
            bot.fsm.clear(user_id)
            return True
        clarifications = [*(data.get("edit_clarifications") or []), text]
        await _start_edit_draft(bot, message, str(raw_text), clarifications)
        return True
    if state == STATE_EDIT_SUBJECT:
        data = bot.fsm.get_data(user_id)
        homework_id = int(data.get("edit_homework_id") or 0)
        subject = None if text in {"-", "—", "–"} else (text or None)
        await _patch_and_show(bot, message, homework_id, {"subject": subject})
        return True
    if state == STATE_EDIT_DESCRIPTION:
        data = bot.fsm.get_data(user_id)
        homework_id = int(data.get("edit_homework_id") or 0)
        if not text:
            await _show(bot, message, "Описание не должно быть пустым.")
            return True
        await _patch_and_show(
            bot, message, homework_id, {"description": text}
        )
        return True
    if state == STATE_EDIT_DEADLINE:
        data = bot.fsm.get_data(user_id)
        homework_id = int(data.get("edit_homework_id") or 0)
        parsed = formatting.parse_deadline_input(text)
        if parsed is None:
            await _show(bot, message, "Не понял дату. " + EDIT_DEADLINE_PROMPT)
            return True
        await _patch_and_show(
            bot,
            message,
            homework_id,
            {"deadline": parsed.isoformat(), "deadline_from_schedule": False},
        )
        return True
    return True


async def handle_state_media(bot, message) -> bool:
    """Фото/документ в активном состоянии; True — событие использовано."""
    user_id = _user_id(message)
    state = bot.fsm.get_state(user_id)
    if state == STATE_DRAFT_CONFIRM:
        await _add_draft_attachment(bot, message)
        return True
    if state == STATE_EDIT_ATTACHMENT:
        data = bot.fsm.get_data(user_id)
        await _add_attachment_to_item(
            bot,
            message,
            int(data.get("edit_homework_id") or 0),
            from_card=bool(data.get("attachments_from_card")),
            context=data.get("attachments_context"),
        )
        return True
    if state in HOMEWORK_STATES:
        await bot.send(_peer_id(message), TEXT_EXPECTED_HINT)
        return True
    return False


__all__ = [
    "HOMEWORK_STATES",
    "handle_callback",
    "handle_free_media",
    "handle_free_text",
    "handle_homework",
    "handle_search",
    "handle_state_media",
    "handle_state_text",
]
