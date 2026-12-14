"""Приём домашних заданий текстом и просмотр списка.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.

Приём ДЗ двухшаговый: свободный текст уходит в `POST /homework/draft` (в базе
по нему НИЧЕГО не создаётся), бот показывает предпросмотр и три кнопки —
сохранить, уточнить, отменить. Запись появляется только после «✅ Всё верно»,
поэтому мусор вроде «машина» в списке не оседает.

Текст принимается лишь в приватном чате. Свободный текст вне FSM
(`StateFilter(None)`) — новое задание; текст в `waiting_for_clarification` —
уточнение к текущему черновику. В `confirming` текст не обрабатывается вообще:
там ждём нажатия кнопки.

`/list` показывает актуальные задания и внизу кнопку переключения на архив
(`list:archive:<0|1>`). `/search` ищет по предмету и описанию всех заданий
группы: с аргументом (`/search параграф 12`) — сразу, без аргумента — через
FSM (`SearchStates.waiting_for_query`), чтобы запрос можно было набрать
обычным текстом.

Кнопки подтверждения привязаны к конкретному сообщению-предпросмотру: его id
лежит в FSM (`draft_message_id`). После повторного разбора предыдущий предпросмотр
остаётся в чате с живыми на вид кнопками, и без такой привязки нажатие на них
сработало бы по НОВОМУ черновику. Число раундов уточнения ограничено
`MAX_CLARIFICATION_ROUNDS`.

Вложения (Шаг 12.2): фото и документы прикладываются к черновику и живут в FSM
вместе с ним (`attachments`), а уходят на бэкенд только в момент подтверждения —
черновик по-прежнему ничего не пишет в базу. Файл с подписью сразу создаёт
черновик (`caption` = текст задания), файл без подписи просит подпись, а файл,
присланный на уже разобранном черновике, дописывается в список (не больше
`MAX_ATTACHMENTS`). Кнопка «📎 Файлы (N)» в списке отправляет файлы в чат по
`telegram_file_id` — сами байты лежат в Telegram, не у бэкенда.
"""

from __future__ import annotations

import base64
import io
import logging
import mimetypes

import httpx
from aiogram import F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    ADD_MANUAL_DEADLINE_CALLBACK,
    ADD_MANUAL_DEADLINE_NONE_CALLBACK,
    ADD_MANUAL_DESCRIPTION_CALLBACK,
    ADD_MANUAL_SUBJECT_CALLBACK,
    ADD_PREVIEW_CANCEL_CALLBACK,
    ADD_PREVIEW_CLARIFY_CALLBACK,
    ADD_PREVIEW_CONFIRM_CALLBACK,
    ADD_PREVIEW_DUPLICATE_FORCE_CALLBACK,
    ADD_PREVIEW_DUPLICATE_SKIP_CALLBACK,
    ADD_START_CALLBACK,
    CARD_BACK_CALLBACK_PREFIX,
    CARD_CALLBACK_PREFIX,
    CARD_TOGGLE_CALLBACK_PREFIX,
    DELETE_CALLBACK_PREFIX,
    DELETE_CANCEL_CALLBACK_PREFIX,
    DELETE_CONFIRM_CALLBACK_PREFIX,
    EDIT_ATTACHMENTS_CALLBACK_PREFIX,
    EDIT_ATTACHMENTS_LIMIT_TEXT,
    EDIT_ATTACHMENT_ADD_CALLBACK_PREFIX,
    EDIT_ATTACHMENT_DELETE_CALLBACK_PREFIX,
    EDIT_ATTACHMENT_PROMPT,
    EDIT_ATTACHMENT_TOO_LARGE_TEXT,
    EDIT_BACK_CALLBACK,
    EDIT_CALLBACK_PREFIX,
    EDIT_CANCELLED_TEXT,
    EDIT_CANCEL_CALLBACK_PREFIX,
    EDIT_DEADLINE_CALLBACK_PREFIX,
    EDIT_DEADLINE_INPUT_CALLBACK_PREFIX,
    EDIT_DEADLINE_INVALID_TEXT,
    EDIT_DEADLINE_NONE_CALLBACK_PREFIX,
    EDIT_DEADLINE_PROMPT,
    EDIT_DEADLINE_SCHEDULE_CALLBACK_PREFIX,
    EDIT_DELETE_DONE_TEXT,
    EDIT_DESCRIPTION_CALLBACK_PREFIX,
    EDIT_DESCRIPTION_EMPTY_TEXT,
    EDIT_DESCRIPTION_PROMPT,
    EDIT_MANUAL_CALLBACK_PREFIX,
    EDIT_MANUAL_DEADLINE_CALLBACK_PREFIX,
    EDIT_MANUAL_DEADLINE_NONE_CALLBACK_PREFIX,
    EDIT_MANUAL_DESCRIPTION_CALLBACK_PREFIX,
    EDIT_MANUAL_SUBJECT_CALLBACK_PREFIX,
    EDIT_NOT_ALLOWED_TEXT,
    EDIT_PREVIEW_APPLY_CALLBACK_PREFIX,
    EDIT_PREVIEW_BACK_CALLBACK_PREFIX,
    EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX,
    EDIT_PREVIEW_CLARIFY_CALLBACK_PREFIX,
    EDIT_SAVED_TEXT,
    EDIT_STALE_TEXT,
    EDIT_START_CALLBACK_PREFIX,
    EDIT_SUBJECT_CALLBACK_PREFIX,
    EDIT_SUBJECT_CLEAR_CALLBACK_PREFIX,
    EDIT_SUBJECT_PROMPT,
    FILES_BACK_CALLBACK_PREFIX,
    FILES_DELETE_CALLBACK_PREFIX,
    HOMEWORK_SCOPE_GROUP,
    HOMEWORK_SCOPE_PERSONAL,
    MAX_HOMEWORK_ATTACHMENTS,
    SCOPE_TOGGLE_CALLBACK,
    SEARCH_BACK_CALLBACK,
    SEARCH_NEW_CALLBACK,
    SORT_BY_DEADLINE,
    SORT_BY_SUBJECT,
    TEXT_EXPECTED_HINT,
    edit_cancel_keyboard,
    edit_prompt_keyboard,
    format_homework_attachments_screen,
    format_homework_card,
    format_homework_deadline_menu,
    format_homework_delete_confirm,
    format_homework_draft,
    format_homework_edit_clarification,
    format_homework_edit_manual_fallback,
    format_homework_edit_menu,
    format_homework_edit_preview,
    format_homework_edit_prompt,
    format_homework_list,
    format_homework_manual_draft,
    format_search_results,
    parse_deadline_input,
)
from bot.handlers.start import MENU_HINT_TEXT
from bot.keyboards import (
    MAIN_MENU_BUTTONS,
    empty_keyboard,
    homework_add_prompt_keyboard,
    homework_confirmation_keyboard,
    homework_manual_keyboard,
    main_menu_keyboard,
    onboarding_keyboard,
    search_cancel_keyboard,
)
from bot.states import HomeworkEditStates, HomeworkStates, SearchStates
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
    SEARCH_PROMPT_TEXT,
)

logger = logging.getLogger("miracle.bot.homework")

router = Router(name="homework")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
STALE_CONFIRMATION_TEXT = "Это подтверждение устарело, отправьте задание заново"
CLARIFICATION_PROMPT_TEXT = "Напишите уточнение: предмет, дату или что уточнить."
CANCELLED_TEXT = "Отменено, задание не записано"

# Сколько раундов уточнения допускаем на один черновик. Каждый раунд — это
# повторный разбор в LLM, а в промпт уходит исходный текст плюс ВЕСЬ список
# уточнений, поэтому без предела пользователь мог бы гонять «Уточнить» вечно.
MAX_CLARIFICATION_ROUNDS = 5

# Вложения (Шаг 12.2). Лимит совпадает с бэкендом (schemas.MAX_ATTACHMENTS_PER_HOMEWORK):
# бот проверяет его сам, чтобы не гонять в API заведомо отклоняемый запрос.
MAX_ATTACHMENTS = 5
# 20 МБ — предел Bot API на скачивание файла ботом; файлы больше лимита
# Telegram всё равно не отдаст, поэтому отклоняем их сразу, а не после 422.
MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024
# Потолок серверного хранилища (настройка бэкенда MAX_ATTACHMENT_BYTES).
# Файл больше него не отправляем базой64: бэкенд всё равно ответит 413, а
# сохранение задания при этом не должно падать — остаётся telegram_file_id.
MAX_STORED_ATTACHMENT_SIZE = 10 * 1024 * 1024

# Форматы, которые принимает серверное хранилище (совпадает с белым списком
# backend/app/storage.py). Неподдерживаемый формат бот даже не скачивает:
# иначе бэкенд отклонил бы ВСЁ задание с 400, хотя раньше такой документ
# спокойно жил в Telegram по file_id.
STORABLE_EXTENSIONS = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
        ".csv",
        ".txt",
        ".zip",
    }
)
STORABLE_MIME_TYPES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "text/csv",
        "text/plain",
        "application/zip",
    }
)

ATTACHMENT_TOO_LARGE_TEXT = "Файл слишком большой (максимум 20 МБ)."
ATTACHMENTS_LIMIT_TEXT = "К одному заданию можно прикрепить не более 5 файлов."
ATTACHMENT_CAPTION_PROMPT_TEXT = (
    "Добавьте к файлу подпись с предметом и заданием "
    "(или сначала отправьте текст задания, а затем прикрепите файл к черновику)."
)
UNSUPPORTED_CONTENT_TEXT = "Принимаю только текст, фото и документы."
ATTACHMENTS_NOT_FOUND_TEXT = "Вложения не найдены"


async def _is_not_command(message: Message) -> bool:
    """Пропустить дальше только свободный текст, а не команду и не меню.

    Тексты кнопок нижнего меню (`MAIN_MENU_BUTTONS`) — это не домашнее
    задание: их обрабатывает отдельный роутер меню, а здесь стоит вторая
    линия защиты — даже если порядок роутеров когда-то изменится, кнопка не
    станет черновиком ДЗ.
    """
    text = (message.text or "").strip()
    if text in MAIN_MENU_BUTTONS:
        return False
    return not text.startswith("/")


def _api_error_text(error: ApiError) -> tuple[str, InlineKeyboardMarkup | None]:
    """Текст и клавиатура для ошибки бэкенда — один набор на все хендлеры."""
    if error.status_code == 404:
        return "Сначала нажмите /start", None
    if error.status_code == 400:
        return NOT_IN_GROUP_TEXT, onboarding_keyboard()
    if error.status_code == 403:
        return (
            "У вас нет права добавлять задания. "
            "Попросите владельца группы выдать его.",
            None,
        )
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT, None
    return GENERIC_ERROR_TEXT, None


def _log_api_error(error: ApiError, context: str) -> None:
    """404/400/403 — ожидаемые ответы (они не баг), логировать их незачем."""
    if error.status_code not in (404, 400, 403):
        logger.warning(
            "Backend returned %s on %s: %s",
            error.status_code,
            context,
            error.detail,
        )


async def _handle_api_error(message: Message, error: ApiError, context: str) -> None:
    """Показать пользователю понятный текст по HTTP-статусу бэкенда."""
    _log_api_error(error, context)
    text, keyboard = _api_error_text(error)
    await message.answer(text, reply_markup=keyboard)


async def _answer_callback_error(
    callback: CallbackQuery,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
) -> None:
    """Ответить на колбэк ошибкой: снять «часики» и прислать текст сообщением.

    Сообщением, а не alert'ом: в alert клавиатуру не приложишь, а для 400 нужен
    `onboarding_keyboard()`.
    """
    await callback.answer()
    await callback.message.answer(text, reply_markup=keyboard)


async def _handle_callback_api_error(
    callback: CallbackQuery, error: ApiError, context: str
) -> None:
    _log_api_error(error, context)
    text, keyboard = _api_error_text(error)
    await _answer_callback_error(callback, text, keyboard)


async def _edit_message(callback: CallbackQuery, text: str) -> None:
    """Заменить сообщение с черновиком итогом и убрать кнопки подтверждения."""
    try:
        await callback.message.edit_text(text, reply_markup=empty_keyboard())
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise


def _is_current_draft_message(callback: CallbackQuery, data: dict) -> bool:
    """Нажата ли кнопка на сообщении актуального черновика.

    Предыдущий предпросмотр остаётся в чате вместе с кнопками, поэтому сверяем
    id сообщения с сохранённым в FSM: иначе «✅ Всё верно» на старом сообщении
    сохранило бы (а «❌ Отменить» — отменило) новый черновик, которого на этом
    сообщении пользователь не видел.
    """
    draft_message_id = data.get("draft_message_id")
    if draft_message_id is None or callback.message is None:
        # Сохранённого id нет (состояние выставлено не этим кодом) или
        # сообщение недоступно — не мешаем нажатию.
        return True
    return callback.message.message_id == draft_message_id


def _extract_attachment(message: Message) -> tuple[dict | None, str | None]:
    """Взять вложение из сообщения: пара «вложение | текст ошибки».

    У фото берём последний элемент `message.photo`: Telegram отдаёт превью по
    возрастанию размера, поэтому самое большое — последнее (именно его нужно
    отправлять обратно, `file_id` превью ведёт на миниатюру). Для документа
    берётся сам файл.

    Размер проверяем здесь, а не на бэкенде: тот про `file_size` ничего не
    знает (в запрос уходит только `file_id`), а Telegram не даст боту скачать
    файл больше 20 МБ.
    """
    if message.photo:
        candidate = message.photo[-1]
        file_type = "photo"
        # Telegram всегда сжимает обычные фото в JPEG.
        mime_type = "image/jpeg"
        file_name = None
    elif message.document:
        candidate = message.document
        file_type = "document"
        mime_type = getattr(candidate, "mime_type", None)
        file_name = getattr(candidate, "file_name", None)
    else:
        # Ни фото, ни документа (стикер, голосовое и т.п.).
        return None, None

    file_size = getattr(candidate, "file_size", None)
    if file_size is not None and file_size > MAX_ATTACHMENT_SIZE:
        return None, ATTACHMENT_TOO_LARGE_TEXT

    return {
        "telegram_file_id": candidate.file_id,
        "file_type": file_type,
        # mime и имя нужны, если бот скачает байты для серверного хранилища:
        # по ним бэкенд проверит белый список форматов.
        "mime_type": mime_type,
        "file_name": file_name,
        # Размер — чтобы шаги вроде «добавить вложение к заданию» (Шаг 23.2)
        # отказывали ДО скачивания файла, а не после мегабайт трафика.
        "file_size": file_size,
    }, None


async def _can_post_homework(telegram_user_id: int) -> bool:
    """Есть ли у участника право публиковать в группе (Шаг 23.2).

    Право решает бэкенд (`GET /groups/me` → `can_post`), бот его не угадывает.
    Любой сбой запроса трактуется как «права нет»: в худшем случае задание
    станет личным, а не пропадёт с ошибкой 403. Без группы черновик всё равно
    ответит 400, и пользователь увидит онбординг.
    """
    try:
        group = await api_client.get_my_group(telegram_user_id)
    except ApiError as error:
        _log_api_error(error, "get_my_group")
        return False
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        return False
    return bool(group and group.get("can_post"))


def _manual_draft_from(raw_text: str, fallback: dict | None = None) -> dict:
    """Собрать ручной черновик, не теряя уже введённые поля.

    Если LLM уже что-то разобрала (ошибка случилась на уточнении), берём её
    subject/description/deadline; иначе подставляем исходный текст в описание,
    чтобы пользователю не пришлось набирать его заново.
    """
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


async def _show_manual_preview(
    message: Message,
    state: FSMContext,
    raw_text: str,
    clarifications: list[str],
    attachments: list[dict],
    scope: str,
    can_toggle_scope: bool,
    *,
    fallback_draft: dict | None = None,
    edit_message_id: int | None = None,
) -> None:
    """Открыть `homework.add.preview` в ручном режиме.

    Текст/вложения сохраняются в FSM: подтверждение и повторное редактирование
    полей работают без LLM. Ошибка сети или 5xx при разборе больше не тупик.
    """
    draft = _manual_draft_from(raw_text, fallback_draft)
    text = format_homework_manual_draft(
        draft,
        attachments_count=len(attachments),
        scope=scope,
        can_toggle_scope=can_toggle_scope,
    )
    keyboard = homework_manual_keyboard(
        scope=scope, can_toggle_scope=can_toggle_scope
    )
    if edit_message_id is None:
        sent = await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        draft_message_id = sent.message_id
    else:
        draft_message_id = edit_message_id
        try:
            await message.bot.edit_message_text(
                text,
                chat_id=message.chat.id,
                message_id=edit_message_id,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in str(error):
                raise

    await state.set_state(HomeworkStates.confirming)
    await state.update_data(
        raw_text=raw_text,
        clarifications=clarifications,
        draft=draft,
        draft_message_id=draft_message_id,
        attachments=list(attachments),
        scope=scope,
        can_toggle_scope=can_toggle_scope,
    )


async def _return_to_manual_preview(
    message: Message, state: FSMContext, draft: dict
) -> None:
    """Вернуться в ручной предпросмотр после ввода поля."""
    data = await state.get_data()
    await state.set_state(HomeworkStates.confirming)
    await state.update_data(draft=draft)
    await _refresh_draft_preview(
        message,
        draft,
        list(data.get("attachments") or []),
        data.get("draft_message_id"),
        scope=data.get("scope") or HOMEWORK_SCOPE_GROUP,
        can_toggle_scope=bool(data.get("can_toggle_scope")),
    )


async def _start_draft(
    message: Message,
    state: FSMContext,
    raw_text: str,
    clarifications: list[str],
    attachments: list[dict] | None = None,
    scope: str | None = None,
    fallback_draft: dict | None = None,
) -> None:
    """Разобрать текст и показать предпросмотр с кнопками подтверждения.

    Состояние выставляется ТОЛЬКО при успешном разборе. При ошибке состояние
    сбрасывается: иначе после неудачного уточнения пользователь залип бы в
    `waiting_for_clarification`, а черновика для подтверждения у него нет.
    Предпросмотр отправляется до записи состояния: id этого сообщения хранится
    в FSM (`draft_message_id`) и отличает кнопки актуального черновика от кнопок
    предыдущего.

    `attachments` — уже приложенные файлы. Через повторный разбор (уточнение)
    список приходит ИЗ FSM, иначе приложенное фото молча терялось бы на каждом
    раунде уточнения.

    `scope` (Шаг 23.2): None — решаем по праву публикации (есть право →
    групповое, нет → личное); явное значение сохраняется при уточнении
    черновика, чтобы переключение области не сбрасывалось.

    `fallback_draft` (Шаг 29.5b) — уже введённые поля. Если LLM недоступна,
    они не теряются: открываем ручное заполнение поверх них.
    """
    attachments = list(attachments or [])
    can_toggle_scope = await _can_post_homework(message.from_user.id)
    if scope is None:
        scope = (
            HOMEWORK_SCOPE_GROUP if can_toggle_scope else HOMEWORK_SCOPE_PERSONAL
        )
    elif not can_toggle_scope:
        # Без права публикации групповое задание всё равно отклонят (403),
        # поэтому держимся личной области, даже если она пришла из FSM.
        scope = HOMEWORK_SCOPE_PERSONAL

    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        draft = await api_client.draft_homework(
            message.from_user.id, raw_text, clarifications, scope=scope
        )
    except ApiError as error:
        if error.status_code >= 500:
            # 502/503 — LLM недоступна: не показываем общую ошибку и не теряем
            # введённый текст, а открываем ручное заполнение.
            _log_api_error(error, "draft_homework")
            await _show_manual_preview(
                message,
                state,
                raw_text,
                clarifications,
                attachments,
                scope,
                can_toggle_scope,
                fallback_draft=fallback_draft,
            )
            return
        await state.clear()
        await _handle_api_error(message, error, "draft_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on draft_homework: %s", error)
        await _show_manual_preview(
            message,
            state,
            raw_text,
            clarifications,
            attachments,
            scope,
            can_toggle_scope,
            fallback_draft=fallback_draft,
        )
        return
    except Exception:  # noqa: BLE001 — не роняем polling из-за одного апдейта
        await state.clear()
        logger.exception("Unexpected error on draft_homework")
        await message.answer(GENERIC_ERROR_TEXT)
        return

    # Сообщение отправляем ДО записи состояния: его id нужен, чтобы отличать
    # кнопки актуального предпросмотра от кнопок предыдущего. Заодно падение
    # отправки не оставит пользователя в `confirming` без предпросмотра.
    sent = await message.answer(
        format_homework_draft(
            draft,
            attachments_count=len(attachments),
            scope=scope,
            can_toggle_scope=can_toggle_scope,
        ),
        parse_mode="HTML",
        reply_markup=homework_confirmation_keyboard(
            is_duplicate=bool(draft.get("is_duplicate")),
            scope=scope,
            can_toggle_scope=can_toggle_scope,
        ),
    )
    await state.set_state(HomeworkStates.confirming)
    await state.update_data(
        raw_text=raw_text,
        clarifications=clarifications,
        draft=draft,
        draft_message_id=sent.message_id,
        attachments=attachments,
        scope=scope,
        can_toggle_scope=can_toggle_scope,
    )


async def _refresh_draft_preview(
    message: Message,
    draft: dict,
    attachments: list[dict],
    draft_message_id: int | None,
    scope: str = HOMEWORK_SCOPE_GROUP,
    can_toggle_scope: bool = False,
) -> int:
    """Перерисовать предпросмотр с новым счётчиком вложений или областью.

    Возвращает id сообщения-предпросмотра: обычно тот же, но если id в FSM не
    оказалось (состояние выставлено не этим кодом), присылаем новый
    предпросмотр и запоминаем его id.
    """
    text = (
        format_homework_manual_draft(
            draft,
            attachments_count=len(attachments),
            scope=scope,
            can_toggle_scope=can_toggle_scope,
        )
        if draft.get("manual")
        else format_homework_draft(
            draft,
            attachments_count=len(attachments),
            scope=scope,
            can_toggle_scope=can_toggle_scope,
        )
    )
    keyboard = (
        homework_manual_keyboard(scope=scope, can_toggle_scope=can_toggle_scope)
        if draft.get("manual")
        else homework_confirmation_keyboard(
            is_duplicate=bool(draft.get("is_duplicate")),
            scope=scope,
            can_toggle_scope=can_toggle_scope,
        )
    )
    if draft_message_id is None:
        sent = await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        return sent.message_id

    try:
        await message.bot.edit_message_text(
            text,
            chat_id=message.chat.id,
            message_id=draft_message_id,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except TelegramBadRequest as error:
        # Повторное добавление того же файла даёт идентичный текст.
        if "message is not modified" not in str(error):
            raise
    return draft_message_id


async def _download_attachment_bytes(bot, file_id: str) -> bytes:
    """Скачать файл из Telegram в память.

    Отдельная функция — единственная точка скачивания вложений ДЗ здесь:
    тесты подменяют её, поэтому ни один тест не ходит в сеть Telegram.
    """
    buffer = io.BytesIO()
    await bot.download(file_id, destination=buffer)
    return buffer.getvalue()


def _attachment_filename(attachment: dict, mime_type: str | None) -> str:
    """Безопасное имя файла для BufferedInputFile."""
    extension = mimetypes.guess_extension(mime_type or "") or ""
    # mimetypes на некоторых системах отдаёт .jpe вместо привычного .jpg.
    if extension == ".jpe":
        extension = ".jpg"
    if not extension and attachment.get("file_type") == "photo":
        extension = ".jpg"
    return f"attachment-{attachment.get('id', 'file')}{extension}"


def _is_storable_attachment(attachment: dict) -> bool:
    """Может ли бэкенд принять этот файл в серверное хранилище.

    Фото Telegram — всегда JPEG. У документа смотрим расширение и mime:
    достаточно одного совпадения с белым списком.
    """
    if attachment.get("file_type") == "photo":
        return True

    file_name = (attachment.get("file_name") or "").lower()
    extension = ""
    if "." in file_name:
        extension = "." + file_name.rsplit(".", 1)[1]
    mime_type = (attachment.get("mime_type") or "").split(";", 1)[0].strip().lower()
    return (
        extension in STORABLE_EXTENSIONS
        or mime_type in STORABLE_MIME_TYPES
    )


async def _prepare_attachments_for_save(bot, attachments: list[dict]) -> list[dict]:
    """Дополнить вложения черновика содержимым для серверного хранилища.

    Telegram `file_id` остаётся в payload в любом случае. Если байты удалось
    скачать и файл не больше лимита хранилища — добавляем `file_base64` с
    `mime_type`/`filename`, чтобы файл из бота был виден и в Mini App.

    Любая ошибка скачивания (сеть, лимит Bot API, отсутствие файла) — это
    graceful fallback: отправляем только `file_id`, сохранение задания не
    должно падать из-за вложения.
    """
    prepared: list[dict] = []
    for attachment in attachments:
        payload = {
            "telegram_file_id": attachment.get("telegram_file_id"),
            "file_type": attachment.get("file_type"),
        }
        file_id = attachment.get("telegram_file_id")
        if not file_id:
            prepared.append(payload)
            continue
        if not _is_storable_attachment(attachment):
            prepared.append(payload)
            continue

        try:
            data = await _download_attachment_bytes(bot, file_id)
        except Exception:  # noqa: BLE001 — любое падение скачивания не критично
            logger.warning(
                "Failed to download attachment %s, saving file_id only",
                file_id,
                exc_info=True,
            )
            prepared.append(payload)
            continue

        if not data or len(data) > MAX_STORED_ATTACHMENT_SIZE:
            logger.warning(
                "Attachment %s is empty or too large for server storage, "
                "saving file_id only",
                file_id,
            )
            prepared.append(payload)
            continue

        payload["file_base64"] = base64.b64encode(data).decode("ascii")
        if attachment.get("mime_type"):
            payload["mime_type"] = attachment["mime_type"]
        if attachment.get("file_name"):
            payload["filename"] = attachment["file_name"]
        prepared.append(payload)
    return prepared


async def _confirm_draft(
    callback: CallbackQuery,
    state: FSMContext,
    draft: dict,
    raw_text: str,
    attachments: list[dict],
    scope: str = HOMEWORK_SCOPE_GROUP,
) -> None:
    """Сохранить подтверждённый черновик.

    При ошибке состояние НЕ сбрасывается: предпросмотр и кнопки остаются на
    месте, поэтому «Всё верно» можно нажать ещё раз.

    `scope` (Шаг 23.2) — выбранная область: `group` (проверит право
    публикации) или `personal` (личное задание участника).

    После сохранения открываем карточку нового задания (раздел 2.2), а не
    оставляем текст-подтверждение: это одинаковое правило для TG и VK.
    """
    if draft.get("manual") and not (draft.get("description") or "").strip():
        # Описание обязательно: не сохраняем частичный черновик.
        await callback.answer(
            HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT, show_alert=True
        )
        return

    # Скачиваем файлы до запроса: если это не удалось, задание всё равно
    # сохранится с telegram_file_id (см. _prepare_attachments_for_save).
    prepared_attachments = await _prepare_attachments_for_save(
        callback.message.bot, attachments
    )
    try:
        result = await api_client.save_homework(
            callback.from_user.id,
            raw_text,
            draft.get("subject"),
            draft.get("description"),
            draft.get("deadline"),
            # Для дубликата «Добавить всё равно» — это явный выбор создать
            # новое задание: duplicate_of_id не отправляем, иначе бэкенд вернёт
            # существующую запись. Остальные сценарии сохраняют прежний
            # идемпотентный контракт.
            None if draft.get("is_duplicate") else draft.get("duplicate_of_id"),
            attachments=prepared_attachments,
            # Срок мог быть подобран по расписанию: подтверждаем флаг вместе с
            # датой, иначе бэкенд зафризит его на сегодняшней дате.
            deadline_from_schedule=bool(draft.get("deadline_from_schedule")),
            scope=scope,
        )
    except ApiError as error:
        await _handle_callback_api_error(callback, error, "save_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on save_homework: %s", error)
        await _answer_callback_error(callback, SERVICE_UNAVAILABLE_TEXT)
        return
    except Exception:  # noqa: BLE001 — не роняем polling из-за одного апдейта
        logger.exception("Unexpected error on save_homework")
        await _answer_callback_error(callback, GENERIC_ERROR_TEXT)
        return

    await state.clear()
    await callback.answer()
    await _show_card_message(
        callback,
        result,
        False,
        SORT_BY_DEADLINE,
        0,
        "list",
        edit=True,
    )


async def _send_homework_list(
    message: Message,
    include_archived: bool,
    sort_by: str = SORT_BY_DEADLINE,
    user_id: int | None = None,
    page: int = 0,
    edit: bool = False,
) -> None:
    """Показать список ДЗ с кнопками архива и переключения сортировки.

    По умолчанию порядок по срочности (`sort_by=deadline`): сверху то, что
    нужно сделать раньше. Группировка по предметам остаётся в один тап через
    кнопку `list:sort:subject`.

    `user_id` передаётся явно из callback-хендлеров: `callback.message` — это
    сообщение БОТА, и его `from_user` — сам бот, а не пользователь.
    """
    user_id = user_id if user_id is not None else message.from_user.id
    try:
        items = await api_client.list_homework(
            user_id, include_archived, sort_by=sort_by
        )
    except ApiError as error:
        await _handle_api_error(message, error, "list_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return

    text, keyboard = format_homework_list(
        items,
        user_id,
        include_archived=include_archived,
        show_archive_toggle=True,
        sort_by=sort_by,
        show_sort_toggle=True,
        show_add=True,
        page=page,
        source="list",
    )
    if edit:
        await message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.message(Command("list"))
async def handle_list(message: Message) -> None:
    """Показать список заданий по срочности (архив — кнопкой внизу).

    По умолчанию — только актуальные и порядок по сроку: сверху просроченные,
    затем ближайшие, внизу задания без срока. Группировка по предметам —
    кнопкой `📚 По предметам`.
    """
    await _send_homework_list(message, include_archived=False)


@router.callback_query(F.data.startswith("list:archive:"))
async def handle_archive_toggle(callback: CallbackQuery) -> None:
    """Переключить список между актуальными заданиями и архивом.

    Callback несёт и текущую сортировку (`list:archive:<0|1>:<sort>`), чтобы
    архив и вид списка не сбрасывали друг друга. Старый формат без сортировки
    тоже поддерживается: сработает дефолт «по срочности».
    """
    parts = callback.data.split(":")
    include_archived = parts[2] == "1" if len(parts) > 2 else False
    sort_by = parts[3] if len(parts) > 3 else SORT_BY_DEADLINE
    if sort_by not in (SORT_BY_SUBJECT, SORT_BY_DEADLINE):
        sort_by = SORT_BY_DEADLINE
    user_id = callback.from_user.id

    try:
        items = await api_client.list_homework(
            user_id, include_archived, sort_by=sort_by
        )
    except ApiError as error:
        await _handle_callback_api_error(callback, error, "list_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_homework: %s", error)
        await _answer_callback_error(callback, SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        # Пока сообщение висело в чате, пользователь мог выйти из группы.
        await _answer_callback_error(
            callback, NOT_IN_GROUP_TEXT, onboarding_keyboard()
        )
        return

    text, keyboard = format_homework_list(
        items,
        user_id,
        include_archived=include_archived,
        show_archive_toggle=True,
        sort_by=sort_by,
        show_sort_toggle=True,
        show_add=True,
        source="list",
    )
    await callback.answer()
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise


@router.callback_query(F.data.startswith("list:sort:"))
async def handle_sort_toggle(callback: CallbackQuery) -> None:
    """Переключить вид списка: по срочности ↔ по предметам (1 тап).

    Callback `list:sort:<sort>:<archive_flag>` несёт и фильтр архива, поэтому
    переключение вида не раскрывает и не прячет архив само по себе.
    """
    parts = callback.data.split(":")
    sort_by = parts[2] if len(parts) > 2 else SORT_BY_DEADLINE
    if sort_by not in (SORT_BY_SUBJECT, SORT_BY_DEADLINE):
        sort_by = SORT_BY_DEADLINE
    include_archived = parts[3] == "1" if len(parts) > 3 else False
    user_id = callback.from_user.id

    try:
        items = await api_client.list_homework(
            user_id, include_archived, sort_by=sort_by
        )
    except ApiError as error:
        await _handle_callback_api_error(callback, error, "list_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_homework: %s", error)
        await _answer_callback_error(callback, SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await _answer_callback_error(
            callback, NOT_IN_GROUP_TEXT, onboarding_keyboard()
        )
        return

    text, keyboard = format_homework_list(
        items,
        user_id,
        include_archived=include_archived,
        show_archive_toggle=True,
        sort_by=sort_by,
        show_sort_toggle=True,
        show_add=True,
        source="list",
    )
    await callback.answer()
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error):
            raise


async def _send_search_results(
    message: Message,
    query: str,
    state: FSMContext | None = None,
    edit: bool = False,
    user_id: int | None = None,
) -> None:
    """Найти задания по запросу и показать результаты.

    Запрос сохраняется в FSM: карточка из результатов должна вернуть «Назад»
    в те же результаты, а не потерять запрос (callback его не несёт).
    """
    user_id = user_id if user_id is not None else message.from_user.id
    try:
        items = await api_client.search_homework(user_id, query)
    except ApiError as error:
        if error.status_code == 400:
            # Пустой запрос — не сбой бэкенда, а просьба ввести текст.
            await message.answer(SEARCH_EMPTY_QUERY_TEXT)
            return
        await _handle_api_error(message, error, "search_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on search_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return

    if state is not None:
        await state.update_data(search_query=query)
    text, keyboard = format_search_results(items, user_id, query)
    if edit:
        await message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.message(Command("search"))
async def handle_search_command(
    message: Message, command: CommandObject, state: FSMContext
) -> None:
    """`/search текст` — искать сразу; `/search` — спросить запрос текстом.

    Команда объявлена до broad-хендлера свободного текста, поэтому `/search`
    никогда не уходит в разбор домашнего задания.
    """
    # Команда всегда начинает заново: незавершённое добавление в расписание или
    # черновик ДЗ не должны «съесть» поисковый запрос.
    await state.clear()
    query = (command.args or "").strip()

    if query:
        await _send_search_results(message, query, state)
        return

    await start_search_prompt(message, state)


async def start_search_prompt(message: Message, state: FSMContext) -> None:
    """Включить ожидание поискового запроса и попросить слово для поиска.

    Общая точка для `/search` без аргумента и кнопки нижнего меню `🔍 Поиск`:
    два входа должны вести себя одинаково. FSM уже очищен вызывающим кодом.
    """
    try:
        group = await api_client.get_my_group(message.from_user.id)
    except ApiError as error:
        await _handle_api_error(message, error, "get_my_group")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_my_group: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if group is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return

    await state.set_state(SearchStates.waiting_for_query)
    await message.answer(SEARCH_PROMPT_TEXT, reply_markup=search_cancel_keyboard())


@router.callback_query(F.data == "search:cancel")
async def handle_search_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить поиск и вернуться в главное меню."""
    await state.clear()
    await callback.answer()
    # Главное меню — reply-клавиатура, её нельзя прикрепить к edit_text:
    # отправляем новое сообщение с подсказкой, как в /start.
    await callback.message.answer(MENU_HINT_TEXT, reply_markup=main_menu_keyboard())


async def _edit_to_search_prompt(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Показать приглашение поиска вместо текущего сообщения."""
    await state.clear()
    await state.set_state(SearchStates.waiting_for_query)
    await callback.answer()
    await callback.message.edit_text(
        SEARCH_PROMPT_TEXT, reply_markup=search_cancel_keyboard()
    )


@router.callback_query(F.data == SEARCH_NEW_CALLBACK)
async def handle_search_new(callback: CallbackQuery, state: FSMContext) -> None:
    """«🔍 Новый запрос» — снова спросить запрос."""
    await _edit_to_search_prompt(callback, state)


@router.callback_query(F.data == SEARCH_BACK_CALLBACK)
async def handle_search_back(callback: CallbackQuery, state: FSMContext) -> None:
    """«◀️ Назад» из результатов — в приглашение поиска."""
    await _edit_to_search_prompt(callback, state)


@router.callback_query(F.data == ADD_START_CALLBACK)
@router.callback_query(F.data == "hw_add")
async def handle_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    """Primary «➕ Добавить»: приглашение прислать задание свободным текстом.

    Сам ввод и разбор черновика не меняются (Шаг 29.5b): следующий текст
    пользователя попадёт в существующий `handle_homework_text`.
    """
    await state.clear()
    await callback.answer()
    await callback.message.answer(
        HOMEWORK_ADD_PROMPT_TEXT, reply_markup=homework_add_prompt_keyboard()
    )


@router.message(F.chat.type == ChatType.PRIVATE, StateFilter(None), F.text, _is_not_command)
async def handle_homework_text(message: Message, state: FSMContext) -> None:
    """Свободный текст вне FSM — новое задание: показываем черновик."""
    text = (message.text or "").strip()
    if not text:
        return

    await _start_draft(message, state, text, [])


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.waiting_for_clarification),
    F.text,
    _is_not_command,
)
async def handle_clarification_text(message: Message, state: FSMContext) -> None:
    """Уточнение к черновику: переразбираем исходный текст вместе с уточнениями.

    Предел `MAX_CLARIFICATION_ROUNDS` проверяется на входе в это состояние
    (`hw:clarify`) — это единственный способ в него попасть, поэтому здесь
    список уточнений не может вырасти выше предела.
    """
    text = (message.text or "").strip()
    if not text:
        return

    data = await state.get_data()
    raw_text = data.get("raw_text")
    if raw_text is None:
        # Черновика в хранилище нет (например, FSM очистился) — считаем текст
        # новым заданием, чтобы пользователь не остался без ответа.
        await state.clear()
        await _start_draft(
            message, state, text, [], attachments=data.get("attachments") or []
        )
        return

    clarifications = [*(data.get("clarifications") or []), text]
    # Вложения и область переживают уточнение: повторный разбор не должен
    # терять файл или сбрасывать выбранное «только для себя». При ошибке LLM
    # текущие поля тоже сохраняются и открывается ручное заполнение.
    await _start_draft(
        message,
        state,
        raw_text,
        clarifications,
        attachments=data.get("attachments") or [],
        scope=data.get("scope"),
        fallback_draft=data.get("draft"),
    )


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(SearchStates.waiting_for_query),
    F.text,
    _is_not_command,
)
async def handle_search_query_text(message: Message, state: FSMContext) -> None:
    """Пользователь набрал поисковый запрос после `/search` без аргументов."""
    text = (message.text or "").strip()
    if not text:
        # Одни пробелы — не сбрасываем ожидание: человек просто нажал Enter.
        await message.answer(SEARCH_PROMPT_TEXT, reply_markup=search_cancel_keyboard())
        return

    # Ожидание запроса снимаем, но данные не чистим: запрос понадобится
    # карточке, чтобы «Назад» вернул в эти же результаты.
    await state.set_state(None)
    await _send_search_results(message, text, state)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(None),
    F.photo | F.document,
)
async def handle_media_with_caption(message: Message, state: FSMContext) -> None:
    """Фото/документ со свободной подписью — новое задание вместе с вложением.

    Подпись играет роль текста задания: `caption` уходит в разбор, а сам файл
    сразу попадает в список вложений черновика. Без подписи разбирать нечего,
    поэтому просим её добавить (вариант «сначала текст» удобнее, когда файл
    уже отправлен: он приложится к черновику следующим сообщением).
    """
    attachment, error_text = _extract_attachment(message)
    if error_text is not None:
        await message.answer(error_text)
        return

    caption = (message.caption or "").strip()
    if not caption or caption.startswith("/"):
        # Подпись-команда не задание: `/list` с фото ничего не описывает.
        await message.answer(ATTACHMENT_CAPTION_PROMPT_TEXT)
        return

    await _start_draft(message, state, caption, [], attachments=[attachment])


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.confirming),
    F.photo | F.document,
)
async def handle_media_for_draft(message: Message, state: FSMContext) -> None:
    """Добавить фото/документ к уже разобранному черновику.

    Предел `MAX_ATTACHMENTS` и размер проверяются здесь: лишний файл Telegram
    уже принял, но бэкенд отклонил бы 6-е вложение целиком (422) — то есть
    потерялось бы задание, а не файл. Поэтому отказываем до сохранения, а
    черновик и состояние оставляем на месте.
    """
    data = await state.get_data()
    draft = data.get("draft")
    if draft is None:
        # Состояние `confirming` без черновика (например, FSM очистился).
        await message.answer(STALE_CONFIRMATION_TEXT)
        return

    attachment, error_text = _extract_attachment(message)
    if error_text is not None:
        await message.answer(error_text)
        return

    attachments = list(data.get("attachments") or [])
    if len(attachments) >= MAX_ATTACHMENTS:
        await message.answer(ATTACHMENTS_LIMIT_TEXT)
        return

    attachments.append(attachment)
    await state.update_data(attachments=attachments)
    draft_message_id = await _refresh_draft_preview(
        message,
        draft,
        attachments,
        data.get("draft_message_id"),
        scope=data.get("scope") or HOMEWORK_SCOPE_GROUP,
        can_toggle_scope=bool(data.get("can_toggle_scope")),
    )
    if draft_message_id != data.get("draft_message_id"):
        await state.update_data(draft_message_id=draft_message_id)


@router.message(F.chat.type == ChatType.PRIVATE, StateFilter(None), ~F.text)
async def handle_unsupported_content(message: Message) -> None:
    """Стикеры, голосовые, видео и прочее — понятный отказ.

    Фото и документы сюда не доходят: их обрабатывает `handle_media_with_caption`
    (он объявлен выше и останавливает цепочку).
    """
    await message.answer(UNSUPPORTED_CONTENT_TEXT)


def _draft_action(callback_data: str) -> str:
    """Свести канонические Action ID и старые `hw:*` к одному действию."""
    canonical = {
        ADD_PREVIEW_CONFIRM_CALLBACK: "confirm",
        ADD_PREVIEW_DUPLICATE_FORCE_CALLBACK: "confirm",
        ADD_PREVIEW_DUPLICATE_SKIP_CALLBACK: "dup_skip",
        ADD_PREVIEW_CLARIFY_CALLBACK: "clarify",
        ADD_PREVIEW_CANCEL_CALLBACK: "cancel",
        ADD_MANUAL_SUBJECT_CALLBACK: "manual_subject",
        ADD_MANUAL_DESCRIPTION_CALLBACK: "manual_description",
        ADD_MANUAL_DEADLINE_CALLBACK: "manual_deadline",
        ADD_MANUAL_DEADLINE_NONE_CALLBACK: "manual_deadline_none",
    }
    if callback_data in canonical:
        return canonical[callback_data]
    if callback_data.startswith("hw:"):
        return callback_data.split(":", 1)[1]
    return callback_data


async def _leave_draft_to_list(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Отмена»/«Не добавлять»: ничего не сохраняем и открываем список."""
    await state.clear()
    await callback.answer()
    await _send_homework_list(
        callback.message,
        False,
        user_id=callback.from_user.id,
        edit=True,
    )


@router.callback_query(
    F.data.startswith("hw:")
    | F.data.startswith("homework.add.preview.")
    | F.data.startswith("homework.add.manual.")
)
async def handle_homework_callback(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопки предпросмотра: подтвердить, уточнить, область, отмена, дубликат."""
    action = _draft_action(callback.data)
    data = await state.get_data()
    draft = data.get("draft")
    raw_text = data.get("raw_text")

    if draft is None or raw_text is None:
        if action == "cancel":
            # «Отмена» на приглашении «➕ Добавить»: черновика ещё нет, но
            # выход в список должен работать.
            await _leave_draft_to_list(callback, state)
            return
        # Кнопка от старого черновика: состояние уже сброшено или бот
        # перезапускался (MemoryStorage). Сохранять нечего.
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return

    if not _is_current_draft_message(callback, data):
        # Кнопка нажата на предыдущем предпросмотре (бот уже прислал новый).
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return

    if action == SCOPE_TOGGLE_CALLBACK:
        # Канонический callback области перехватывается этим общим фильтром
        # раньше отдельного хендлера — делегируем ему.
        await handle_scope_toggle(callback, state)
        return

    if action == "confirm":
        await _confirm_draft(
            callback,
            state,
            draft,
            raw_text,
            data.get("attachments") or [],
            scope=data.get("scope") or HOMEWORK_SCOPE_GROUP,
        )
    elif action == "clarify":
        clarifications = data.get("clarifications") or []
        if len(clarifications) >= MAX_CLARIFICATION_ROUNDS:
            # Лимит исчерпан: не крутим уточнения бесконечно, а переходим к
            # ручному заполнению с уже введёнными данными.
            await callback.answer()
            await _show_manual_preview(
                callback.message,
                state,
                raw_text,
                clarifications,
                list(data.get("attachments") or []),
                data.get("scope") or HOMEWORK_SCOPE_GROUP,
                bool(data.get("can_toggle_scope")),
                fallback_draft=draft,
                edit_message_id=data.get("draft_message_id"),
            )
            return
        await state.set_state(HomeworkStates.waiting_for_clarification)
        await callback.answer()
        await callback.message.answer(CLARIFICATION_PROMPT_TEXT)
    elif action == "dup_skip":
        # Пользователь выбрал не создавать дубль: только чистим состояние и
        # показываем список, к бэкенду не ходим.
        await _leave_draft_to_list(callback, state)
    elif action == "cancel":
        await _leave_draft_to_list(callback, state)
    elif action == "manual_subject":
        await state.set_state(HomeworkStates.manual_subject)
        await callback.answer()
        await callback.message.answer(
            HOMEWORK_MANUAL_SUBJECT_PROMPT,
            reply_markup=homework_add_prompt_keyboard(),
        )
    elif action == "manual_description":
        await state.set_state(HomeworkStates.manual_description)
        await callback.answer()
        await callback.message.answer(
            HOMEWORK_MANUAL_DESCRIPTION_PROMPT,
            reply_markup=homework_add_prompt_keyboard(),
        )
    elif action == "manual_deadline":
        await state.set_state(HomeworkStates.manual_deadline)
        await callback.answer()
        await callback.message.answer(
            HOMEWORK_MANUAL_DEADLINE_PROMPT,
            reply_markup=homework_add_prompt_keyboard(),
        )
    elif action == "manual_deadline_none":
        updated = dict(draft)
        updated["deadline"] = None
        updated["deadline_from_schedule"] = False
        await state.update_data(draft=updated)
        await _refresh_draft_preview(
            callback.message,
            updated,
            list(data.get("attachments") or []),
            data.get("draft_message_id"),
            scope=data.get("scope") or HOMEWORK_SCOPE_GROUP,
            can_toggle_scope=bool(data.get("can_toggle_scope")),
        )
        await callback.answer("Срок убран")
    else:
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)


def _parse_list_context(
    parts: list[str], offset: int
) -> tuple[bool, str, int, str]:
    """Разобрать хвост callback `<archive>:<sort>:<page>:<source>`.

    Мусор в callback не должен ломать экран: неизвестные значения
    откатываются к дефолтам списка.
    """
    include_archived = len(parts) > offset and parts[offset] == "1"
    sort_by = parts[offset + 1] if len(parts) > offset + 1 else SORT_BY_DEADLINE
    if sort_by not in (SORT_BY_SUBJECT, SORT_BY_DEADLINE):
        sort_by = SORT_BY_DEADLINE
    try:
        page = int(parts[offset + 2]) if len(parts) > offset + 2 else 0
    except ValueError:
        page = 0
    source = parts[offset + 3] if len(parts) > offset + 3 else "list"
    if source not in ("list", "search"):
        source = "list"
    return include_archived, sort_by, max(0, page), source


def _card_context(
    archive: bool, sort_by: str, page: int, source: str
) -> str:
    """Хвост контекста для callback карточки и файлов."""
    return f"{1 if archive else 0}:{sort_by}:{page}:{source}"


async def _load_item_for_callback(
    callback: CallbackQuery, homework_id: int
) -> dict | None:
    """Загрузить задание для карточки; ошибку показать alert'ом."""
    try:
        item = await api_client.get_homework(callback.from_user.id, homework_id)
    except ApiError as error:
        _log_api_error(error, "get_homework")
        text, _keyboard = _api_error_text(error)
        await callback.answer(text, show_alert=True)
        return None
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_homework: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return None
    if item is None:
        await callback.answer(EDIT_STALE_TEXT, show_alert=True)
    return item


async def _show_card_message(
    callback: CallbackQuery,
    item: dict,
    archive: bool,
    sort_by: str,
    page: int,
    source: str,
    *,
    edit: bool = False,
) -> None:
    """Отправить или перерисовать карточку задания."""
    text, keyboard = format_homework_card(
        item,
        callback.from_user.id,
        archive=archive,
        sort_by=sort_by,
        page=page,
        source=source,
    )
    if edit:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    else:
        await callback.message.answer(
            text, parse_mode="HTML", reply_markup=keyboard
        )


@router.callback_query(F.data.startswith(CARD_CALLBACK_PREFIX))
async def handle_card(callback: CallbackQuery) -> None:
    """Открыть карточку задания из списка или результатов поиска."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    archive, sort_by, page, source = _parse_list_context(parts, 2)
    item = await _load_item_for_callback(callback, homework_id)
    if item is None:
        return
    await callback.answer()
    await _show_card_message(
        callback, item, archive, sort_by, page, source
    )


@router.callback_query(F.data.startswith(CARD_TOGGLE_CALLBACK_PREFIX))
async def handle_card_toggle(callback: CallbackQuery) -> None:
    """Отметить/снять отметку в карточке и перерисовать карточку."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    archive, sort_by, page, source = _parse_list_context(parts, 2)
    try:
        await api_client.toggle_completion(homework_id, callback.from_user.id)
    except ApiError as error:
        if error.status_code == 404:
            await callback.answer("Задание не найдено", show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось обновить отметку", show_alert=True)
        return
    item = await _load_item_for_callback(callback, homework_id)
    if item is None:
        return
    completed = item.get("completed")
    if not isinstance(completed, bool):
        completed = callback.from_user.id in (item.get("completed_by") or [])
    await callback.answer("Отмечено ✅" if completed else "Отметка снята")
    await _show_card_message(
        callback, item, archive, sort_by, page, source, edit=True
    )


@router.callback_query(F.data.startswith(CARD_BACK_CALLBACK_PREFIX))
async def handle_card_back(callback: CallbackQuery, state: FSMContext) -> None:
    """«◀️ Назад» из карточки — в список-источник с тем же контекстом."""
    parts = callback.data.split(":")
    archive, sort_by, page, source = _parse_list_context(parts, 1)
    await callback.answer()
    if source == "search":
        data = await state.get_data()
        query = data.get("search_query")
        if query:
            await _send_search_results(
                callback.message,
                query,
                state,
                edit=True,
                user_id=callback.from_user.id,
            )
            return
    await _send_homework_list(
        callback.message,
        archive,
        sort_by=sort_by,
        user_id=callback.from_user.id,
        page=page,
        edit=True,
    )


async def _send_attachment_files(
    callback: CallbackQuery, item: dict
) -> None:
    """Отправить сами файлы задания отдельными сообщениями.

    Вложение из Telegram отправляем по `file_id` — Telegram сам пришлёт ровно
    тот файл, который приложил автор. Файл, загруженный из Mini App, `file_id`
    не имеет: его байты скачиваем с бэкенда и отправляем `BufferedInputFile`.
    """
    for attachment in item.get("attachments") or []:
        file_id = attachment.get("telegram_file_id")
        if file_id:
            if attachment.get("file_type") == "photo":
                await callback.message.answer_photo(file_id)
            else:
                await callback.message.answer_document(file_id)
            continue

        # Файл живёт только на сервере (загружен через Mini App).
        try:
            downloaded = await api_client.download_attachment(
                callback.from_user.id, attachment["id"]
            )
        except ApiError as error:
            _log_api_error(error, "download_attachment")
            continue
        except (httpx.ConnectError, httpx.TimeoutException) as error:
            logger.warning("Backend unavailable on download_attachment: %s", error)
            continue

        if downloaded is None:
            continue
        data, mime_type = downloaded
        file = BufferedInputFile(
            data, filename=_attachment_filename(attachment, mime_type)
        )
        if attachment.get("file_type") == "photo" or (
            mime_type or ""
        ).startswith("image/"):
            await callback.message.answer_photo(file)
        else:
            await callback.message.answer_document(file)


@router.callback_query(F.data.startswith("files:"))
async def handle_files(callback: CallbackQuery) -> None:
    """Экран вложений задания: файлы, «➕ Добавить файл» и «◀️ Назад»."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    archive, sort_by, page, source = _parse_list_context(parts, 2)
    item = await _load_item_for_callback(callback, homework_id)
    if item is None:
        return

    await _send_attachment_files(callback, item)
    context = _card_context(archive, sort_by, page, source)
    text, keyboard = format_homework_attachments_screen(
        item,
        back_callback=f"{FILES_BACK_CALLBACK_PREFIX}{homework_id}:{context}",
        delete_callback_prefix=FILES_DELETE_CALLBACK_PREFIX,
        context=context,
    )
    await callback.answer()
    await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data.startswith(FILES_BACK_CALLBACK_PREFIX))
async def handle_files_back(callback: CallbackQuery) -> None:
    """«◀️ Назад» из вложений — в карточку задания."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    archive, sort_by, page, source = _parse_list_context(parts, 2)
    item = await _load_item_for_callback(callback, homework_id)
    if item is None:
        return
    await callback.answer()
    await _show_card_message(
        callback, item, archive, sort_by, page, source, edit=True
    )


@router.callback_query(F.data.startswith(FILES_DELETE_CALLBACK_PREFIX))
async def handle_files_delete(callback: CallbackQuery) -> None:
    """Удалить вложение из карточки задания и перерисовать экран файлов."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    attachment_id = int(parts[2])
    archive, sort_by, page, source = _parse_list_context(parts, 3)
    item = await _load_item_for_callback(callback, homework_id)
    if item is None:
        return
    if not item.get("can_edit"):
        await callback.answer(EDIT_NOT_ALLOWED_TEXT, show_alert=True)
        return
    try:
        await api_client.delete_attachment(
            callback.from_user.id, attachment_id
        )
    except ApiError as error:
        _log_api_error(error, "delete_attachment")
        text, _keyboard = _api_error_text(error)
        await callback.answer(text, show_alert=True)
        return
    refreshed = await _load_item_for_callback(callback, homework_id)
    if refreshed is None:
        return
    await callback.answer("Вложение удалено")
    context = _card_context(archive, sort_by, page, source)
    text, keyboard = format_homework_attachments_screen(
        refreshed,
        back_callback=f"{FILES_BACK_CALLBACK_PREFIX}{homework_id}:{context}",
        delete_callback_prefix=FILES_DELETE_CALLBACK_PREFIX,
        context=context,
    )
    await callback.message.edit_text(
        text, parse_mode="HTML", reply_markup=keyboard
    )


@router.callback_query(F.data.startswith("toggle:"))
async def handle_toggle(callback: CallbackQuery) -> None:
    """Отметить/снять отметку выполнения и обновить сообщение со списком.

    Старый callback `toggle:<id>` означает актуальные задания. Кнопки в
    архиве несут суффикс `:<archive>:<sort>`: после переключения бот
    перерисовывает именно тот список, из которого пришло нажатие.
    """
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    include_archived = parts[2] == "1" if len(parts) > 2 else False
    sort_by = parts[3] if len(parts) > 3 else SORT_BY_DEADLINE
    if sort_by not in (SORT_BY_SUBJECT, SORT_BY_DEADLINE):
        sort_by = SORT_BY_DEADLINE
    try:
        result = await api_client.toggle_completion(
            homework_id, callback.from_user.id
        )
    except ApiError as error:
        if error.status_code == 404:
            await callback.answer("Задание не найдено", show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось обновить отметку", show_alert=True)
        return

    completed = bool(result.get("completed"))
    await callback.answer("Отмечено ✅" if completed else "Отметка снята")

    items = await api_client.list_homework(
        callback.from_user.id, include_archived, sort_by=sort_by
    )
    if items is None:
        return
    text, keyboard = format_homework_list(
        items,
        callback.from_user.id,
        include_archived=include_archived,
        show_archive_toggle=True,
        sort_by=sort_by,
        show_sort_toggle=True,
    )
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — это не ошибка.
        if "message is not modified" not in str(error):
            raise


# --- Личные задания: выбор области черновика (Шаг 23.2) ---


@router.callback_query(F.data == SCOPE_TOGGLE_CALLBACK)
@router.callback_query(F.data == "hw_scope:toggle")
async def handle_scope_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    """Переключить область черновика: для группы ↔ только для себя.

    Кнопка есть только у участника с правом публикации (`can_toggle_scope` в
    FSM). Состояние и текст предпросмотра обновляются вместе: пользователь
    видит, что именно сохранится по «✅ Всё верно».
    """
    data = await state.get_data()
    draft = data.get("draft")
    if draft is None:
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return
    if not data.get("can_toggle_scope"):
        # Участник без права публикации: групповое задание ему всё равно
        # недоступно, поэтому переключать нечего.
        await callback.answer(EDIT_NOT_ALLOWED_TEXT, show_alert=True)
        return
    if not _is_current_draft_message(callback, data):
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return

    current = data.get("scope") or HOMEWORK_SCOPE_GROUP
    scope = (
        HOMEWORK_SCOPE_PERSONAL
        if current == HOMEWORK_SCOPE_GROUP
        else HOMEWORK_SCOPE_GROUP
    )
    await state.update_data(scope=scope)
    attachments = list(data.get("attachments") or [])
    await _refresh_draft_preview(
        callback.message,
        draft,
        attachments,
        data.get("draft_message_id"),
        scope=scope,
        can_toggle_scope=True,
    )
    await callback.answer(
        "👤 Только для себя" if scope == HOMEWORK_SCOPE_PERSONAL else "👥 Для группы"
    )


# --- Редактирование и удаление задания (Шаг 23.2) ---


def _edit_error_text(error: ApiError) -> str:
    """Понятный текст для ошибок правки/удаления задания."""
    if error.status_code == 404:
        return EDIT_STALE_TEXT
    if error.status_code == 403:
        return EDIT_NOT_ALLOWED_TEXT
    if error.status_code == 422:
        return "Проверьте данные: описание не должно быть пустым."
    if error.status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


async def _edit_card(
    callback: CallbackQuery, text: str, keyboard: InlineKeyboardMarkup
) -> None:
    """Заменить сообщение с кнопками новым экраном правки."""
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Нажатие на ту же кнопку даёт идентичный текст — не ошибка.
        if "message is not modified" not in str(error):
            raise


async def _fetch_editable_item(
    callback: CallbackQuery, homework_id: int
) -> dict | None:
    """Прочитать задание и проверить `can_edit` ДО любых изменений.

    Кнопки правки/удаления бот рисует только при `can_edit=True`, но callback
    можно подделать: право перепроверяется здесь, а окончательное решение всё
    равно за бэкендом (403/404 на сам запрос).
    """
    try:
        item = await api_client.get_homework(callback.from_user.id, homework_id)
    except ApiError as error:
        _log_api_error(error, "get_homework")
        await callback.answer(_edit_error_text(error), show_alert=True)
        return None
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on get_homework: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return None

    if item is None:
        await callback.answer(EDIT_STALE_TEXT, show_alert=True)
        return None
    if not item.get("can_edit"):
        await callback.answer(EDIT_NOT_ALLOWED_TEXT, show_alert=True)
        return None
    return item


async def _patch_from_callback(
    callback: CallbackQuery,
    state: FSMContext,
    homework_id: int,
    fields: dict,
) -> None:
    """PATCH задания из callback-шага и перерисовка меню правки."""
    try:
        item = await api_client.update_homework(
            callback.from_user.id, homework_id, fields
        )
    except ApiError as error:
        _log_api_error(error, "update_homework")
        if error.status_code in (403, 404):
            await state.clear()
        await callback.answer(_edit_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on update_homework: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    data = await state.get_data()
    archive, sort_by, page, source = _edit_context_from_data(data)
    from_card = data.get("edit_context") is not None
    await state.clear()
    if from_card:
        await callback.answer(EDIT_SAVED_TEXT)
        await _show_card_message(
            callback, item, archive, sort_by, page, source, edit=True
        )
        return
    text, keyboard = format_homework_edit_menu(item)
    await callback.answer(EDIT_SAVED_TEXT)
    await _edit_card(callback, text, keyboard)


def _edit_patch_from_fields(fields: list[dict]) -> dict:
    """Собрать PATCH только из изменённых полей backend-черновика.

    `deadline=null` отправляется явно: именно так бэкенд снимает срок. Если
    включён режим «по расписанию», выдуманную дату не отправляем вовсе.
    """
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


def _edit_context_from_data(data: dict) -> tuple[bool, str, int, str]:
    context = data.get("edit_context") or {}
    return (
        bool(context.get("archive")),
        str(context.get("sort_by") or SORT_BY_DEADLINE),
        int(context.get("page") or 0),
        str(context.get("source") or "list"),
    )


async def _stale_edit_preview(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Кнопка относится к другому/уже применённому предпросмотру."""
    await state.clear()
    await callback.answer(HOMEWORK_EDIT_STALE_PREVIEW_TEXT, show_alert=True)
    try:
        await callback.message.edit_text(
            HOMEWORK_EDIT_STALE_PREVIEW_TEXT, reply_markup=empty_keyboard()
        )
    except TelegramBadRequest:
        pass


async def _show_edit_manual_fallback_message(
    message: Message, state: FSMContext, *, edit: bool = False
) -> None:
    """Ручной fallback правки: карточка и текущие данные не теряются."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return
    text, keyboard = format_homework_edit_manual_fallback({"id": homework_id})
    await state.set_state(HomeworkEditStates.manual)
    await state.update_data(edit_draft=None, edit_preview_message_id=None)
    if edit:
        await _edit_card(message, text, keyboard)
    else:
        await message.answer(text, reply_markup=keyboard)


async def _start_edit(
    callback: CallbackQuery,
    state: FSMContext,
    homework_id: int,
    *,
    archive: bool = False,
    sort_by: str = SORT_BY_DEADLINE,
    page: int = 0,
    source: str = "list",
) -> None:
    """Открыть приглашение к LLM-правке с сохранением контекста списка."""
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.clear()
    await state.set_state(HomeworkEditStates.waiting_for_text)
    await state.update_data(
        edit_homework_id=homework_id,
        edit_context={
            "archive": archive,
            "sort_by": sort_by,
            "page": page,
            "source": source,
        },
    )
    await callback.answer()
    await _edit_card(
        callback,
        format_homework_edit_prompt(),
        edit_prompt_keyboard(homework_id),
    )


async def _start_edit_draft(
    message: Message,
    state: FSMContext,
    raw_text: str,
    clarifications: list[str],
) -> None:
    """Разобрать свободную правку через backend и показать preview."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return

    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        draft = await api_client.draft_homework_edit(
            message.from_user.id, homework_id, raw_text, clarifications
        )
    except ApiError as error:
        if error.status_code >= 500:
            _log_api_error(error, "draft_homework_edit")
            await _show_edit_manual_fallback_message(message, state)
            return
        await state.clear()
        text = _edit_error_text(error)
        await message.answer(text)
        if error.status_code in (403, 404):
            await _send_homework_list(
                message, include_archived=False, user_id=message.from_user.id
            )
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on draft_homework_edit: %s", error)
        await _show_edit_manual_fallback_message(message, state)
        return
    except Exception:  # noqa: BLE001 — не роняем polling из-за одного апдейта
        await state.clear()
        logger.exception("Unexpected error on draft_homework_edit")
        await message.answer(GENERIC_ERROR_TEXT)
        return

    if draft.get("needs_clarification"):
        if len(clarifications) >= MAX_EDIT_CLARIFICATION_ROUNDS:
            await _show_edit_manual_fallback_message(message, state)
            return
        await state.set_state(HomeworkEditStates.waiting_for_clarification)
        await state.update_data(
            edit_raw_text=raw_text,
            edit_clarifications=list(clarifications),
            edit_draft=draft,
            edit_preview_message_id=None,
        )
        await message.answer(
            format_homework_edit_clarification(draft),
            parse_mode="HTML",
            reply_markup=edit_prompt_keyboard(homework_id),
        )
        return

    text, keyboard = format_homework_edit_preview(draft)
    sent = await message.answer(
        text, parse_mode="HTML", reply_markup=keyboard
    )
    await state.set_state(HomeworkEditStates.preview)
    await state.update_data(
        edit_raw_text=raw_text,
        edit_clarifications=list(clarifications),
        edit_draft=draft,
        edit_preview_message_id=sent.message_id,
    )


async def _is_current_edit_preview(
    callback: CallbackQuery, state: FSMContext
) -> tuple[bool, dict]:
    data = await state.get_data()
    draft = data.get("edit_draft")
    if draft is None:
        return False, data
    if int(draft.get("homework_id") or 0) != int(
        (callback.data or "").split(":", 1)[-1] or 0
    ):
        return False, data
    expected = data.get("edit_preview_message_id")
    if expected is not None and expected != callback.message.message_id:
        return False, data
    return True, data


async def _apply_edit_preview(callback: CallbackQuery, state: FSMContext) -> None:
    """Применить PATCH только из изменённых полей и открыть карточку."""
    current, data = await _is_current_edit_preview(callback, state)
    if not current:
        await _stale_edit_preview(callback, state)
        return
    draft = data.get("edit_draft") or {}
    patch = _edit_patch_from_fields(list(draft.get("fields") or []))
    if not patch:
        await _stale_edit_preview(callback, state)
        return
    homework_id = int(data.get("edit_homework_id") or 0)
    try:
        item = await api_client.update_homework(
            callback.from_user.id, homework_id, patch
        )
    except ApiError as error:
        _log_api_error(error, "update_homework")
        if error.status_code in (403, 404):
            await state.clear()
        await callback.answer(_edit_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on update_homework: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    archive, sort_by, page, source = _edit_context_from_data(data)
    await state.clear()
    await callback.answer(HOMEWORK_EDIT_APPLIED_TEXT)
    await _show_card_message(
        callback,
        item,
        archive,
        sort_by,
        page,
        source,
        edit=True,
    )


async def _clarify_edit_preview(
    callback: CallbackQuery, state: FSMContext
) -> None:
    current, data = await _is_current_edit_preview(callback, state)
    if not current:
        await _stale_edit_preview(callback, state)
        return
    clarifications = list(data.get("edit_clarifications") or [])
    if len(clarifications) >= MAX_EDIT_CLARIFICATION_ROUNDS:
        await callback.answer()
        await _show_edit_manual_fallback_message(
            callback.message, state, edit=True
        )
        return
    homework_id = int(data.get("edit_homework_id") or 0)
    await state.set_state(HomeworkEditStates.waiting_for_clarification)
    await state.update_data(edit_preview_message_id=None)
    await callback.answer()
    await _edit_card(
        callback,
        format_homework_edit_clarification(data.get("edit_draft") or {}),
        edit_prompt_keyboard(homework_id),
    )


async def _back_to_edit_prompt(
    callback: CallbackQuery, state: FSMContext
) -> None:
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        await _edit_message(callback, EDIT_CANCELLED_TEXT)
        await _send_homework_list(
            callback.message, include_archived=False, user_id=callback.from_user.id
        )
        return
    await state.set_state(HomeworkEditStates.waiting_for_text)
    await state.update_data(
        edit_raw_text=None,
        edit_clarifications=[],
        edit_draft=None,
        edit_preview_message_id=None,
    )
    await callback.answer()
    await _edit_card(
        callback,
        format_homework_edit_prompt(),
        edit_prompt_keyboard(int(homework_id)),
    )


async def _cancel_edit(callback: CallbackQuery, state: FSMContext) -> None:
    """Отмена правки: карточка без изменений."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    archive, sort_by, page, source = _edit_context_from_data(data)
    await state.clear()
    if homework_id is None:
        await _edit_message(callback, EDIT_CANCELLED_TEXT)
        await _send_homework_list(
            callback.message, include_archived=False, user_id=callback.from_user.id
        )
        return
    item = await _load_item_for_callback(callback, int(homework_id))
    if item is None:
        return
    await callback.answer()
    await _show_card_message(
        callback, item, archive, sort_by, page, source, edit=True
    )


async def _patch_from_message(
    message: Message,
    state: FSMContext,
    homework_id: int,
    fields: dict,
) -> bool:
    """PATCH задания из шага ввода текста. False — изменение не применилось."""
    try:
        item = await api_client.update_homework(
            message.from_user.id, homework_id, fields
        )
    except ApiError as error:
        _log_api_error(error, "update_homework")
        if error.status_code in (403, 404):
            # Дальше вводить нечего: права/задания больше нет.
            await state.clear()
        await message.answer(_edit_error_text(error))
        return False
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on update_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return False

    data = await state.get_data()
    archive, sort_by, page, source = _edit_context_from_data(data)
    from_card = data.get("edit_context") is not None
    await state.clear()
    if from_card:
        text, keyboard = format_homework_card(
            item,
            message.from_user.id,
            archive=archive,
            sort_by=sort_by,
            page=page,
            source=source,
        )
        await message.answer(EDIT_SAVED_TEXT)
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        return True
    text, keyboard = format_homework_edit_menu(item)
    await message.answer(EDIT_SAVED_TEXT)
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    return True


@router.callback_query(
    F.data.startswith(EDIT_CALLBACK_PREFIX)
    | F.data.startswith(EDIT_START_CALLBACK_PREFIX)
)
async def handle_edit_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """`✏️ Изменить` — приглашение написать свободную правку.

    Старый `hw_edit:<id>` остаётся алиасом нового LLM-flow.
    """
    prefix = (
        EDIT_START_CALLBACK_PREFIX
        if callback.data.startswith(EDIT_START_CALLBACK_PREFIX)
        else EDIT_CALLBACK_PREFIX
    )
    parts = callback.data[len(prefix) :].split(":")
    homework_id = int(parts[0])
    if len(parts) >= 5:
        archive, sort_by, page, source = _parse_list_context(parts, 1)
    else:
        archive, sort_by, page, source = False, SORT_BY_DEADLINE, 0, "list"
    await _start_edit(
        callback,
        state,
        homework_id,
        archive=archive,
        sort_by=sort_by,
        page=page,
        source=source,
    )


@router.callback_query(F.data.startswith(EDIT_PREVIEW_APPLY_CALLBACK_PREFIX))
async def handle_edit_preview_apply(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await _apply_edit_preview(callback, state)


@router.callback_query(F.data.startswith(EDIT_PREVIEW_CLARIFY_CALLBACK_PREFIX))
async def handle_edit_preview_clarify(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await _clarify_edit_preview(callback, state)


@router.callback_query(F.data.startswith(EDIT_PREVIEW_BACK_CALLBACK_PREFIX))
async def handle_edit_preview_back(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await _back_to_edit_prompt(callback, state)


@router.callback_query(F.data.startswith(EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX))
async def handle_edit_preview_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await _cancel_edit(callback, state)


@router.callback_query(
    F.data.startswith(EDIT_MANUAL_CALLBACK_PREFIX)
    & ~F.data.startswith(EDIT_MANUAL_SUBJECT_CALLBACK_PREFIX)
    & ~F.data.startswith(EDIT_MANUAL_DESCRIPTION_CALLBACK_PREFIX)
    & ~F.data.startswith(EDIT_MANUAL_DEADLINE_CALLBACK_PREFIX)
)
async def handle_edit_manual(callback: CallbackQuery, state: FSMContext) -> None:
    """`✏️ Заполнить вручную` — старый edit-flow как fallback."""
    homework_id = int(callback.data[len(EDIT_MANUAL_CALLBACK_PREFIX) :].split(":")[0])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    data = await state.get_data()
    if data.get("edit_homework_id") != homework_id:
        await state.update_data(
            edit_homework_id=homework_id,
            edit_context=data.get("edit_context")
            or {"archive": False, "sort_by": SORT_BY_DEADLINE, "page": 0, "source": "list"},
        )
    await callback.answer()
    await _show_edit_manual_fallback_message(callback.message, state, edit=True)


@router.callback_query(F.data == EDIT_BACK_CALLBACK)
async def handle_edit_back(callback: CallbackQuery, state: FSMContext) -> None:
    """Старый `◀️ Назад` — вернуться к вводу правки."""
    await _back_to_edit_prompt(callback, state)


@router.callback_query(F.data.startswith(EDIT_SUBJECT_CLEAR_CALLBACK_PREFIX))
async def handle_edit_subject_clear(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Убрать предмет» — сбрасываем предмет без ввода текста."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await _patch_from_callback(callback, state, homework_id, {"subject": None})


@router.callback_query(F.data.startswith(EDIT_SUBJECT_CALLBACK_PREFIX))
@router.callback_query(F.data.startswith(EDIT_MANUAL_SUBJECT_CALLBACK_PREFIX))
async def handle_edit_subject_prompt(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`📚 Предмет` — ждём новый предмет текстом."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.set_state(HomeworkEditStates.waiting_for_subject)
    await state.update_data(edit_homework_id=homework_id)
    await callback.answer()
    await callback.message.answer(
        EDIT_SUBJECT_PROMPT, reply_markup=edit_cancel_keyboard(homework_id)
    )


@router.callback_query(F.data.startswith(EDIT_DESCRIPTION_CALLBACK_PREFIX))
@router.callback_query(F.data.startswith(EDIT_MANUAL_DESCRIPTION_CALLBACK_PREFIX))
async def handle_edit_description_prompt(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`📝 Описание` — ждём новое описание текстом."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.set_state(HomeworkEditStates.waiting_for_description)
    await state.update_data(edit_homework_id=homework_id)
    await callback.answer()
    await callback.message.answer(
        EDIT_DESCRIPTION_PROMPT, reply_markup=edit_cancel_keyboard(homework_id)
    )


@router.callback_query(F.data.startswith(EDIT_DEADLINE_SCHEDULE_CALLBACK_PREFIX))
async def handle_edit_deadline_schedule(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«По расписанию» — плавающий срок пересчитает бэкенд."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await _patch_from_callback(
        callback, state, homework_id, {"deadline_from_schedule": True}
    )


@router.callback_query(F.data.startswith(EDIT_DEADLINE_NONE_CALLBACK_PREFIX))
@router.callback_query(
    F.data.startswith(EDIT_MANUAL_DEADLINE_NONE_CALLBACK_PREFIX)
)
async def handle_edit_deadline_none(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Без срока» — снимаем и дату, и плавающий режим."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await _patch_from_callback(
        callback,
        state,
        homework_id,
        {"deadline": None, "deadline_from_schedule": False},
    )


@router.callback_query(F.data.startswith(EDIT_DEADLINE_INPUT_CALLBACK_PREFIX))
async def handle_edit_deadline_input(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """«Ввести дату» — ждём дату текстом."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.set_state(HomeworkEditStates.waiting_for_deadline)
    await state.update_data(edit_homework_id=homework_id)
    await callback.answer()
    await callback.message.answer(
        EDIT_DEADLINE_PROMPT, reply_markup=edit_cancel_keyboard(homework_id)
    )


@router.callback_query(F.data.startswith(EDIT_DEADLINE_CALLBACK_PREFIX))
@router.callback_query(F.data.startswith(EDIT_MANUAL_DEADLINE_CALLBACK_PREFIX))
async def handle_edit_deadline_menu(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`📅 Срок` — подменю со способами задать срок."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.clear()
    text, keyboard = format_homework_deadline_menu(item)
    await callback.answer()
    await _edit_card(callback, text, keyboard)


@router.callback_query(F.data.startswith(EDIT_ATTACHMENT_DELETE_CALLBACK_PREFIX))
async def handle_edit_attachment_delete(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`❌ <файл>` — удалить вложение и перерисовать экран вложений."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    attachment_id = int(parts[2])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    try:
        await api_client.delete_attachment(callback.from_user.id, attachment_id)
    except ApiError as error:
        _log_api_error(error, "delete_attachment")
        await callback.answer(_edit_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on delete_attachment: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await state.clear()
    try:
        refreshed = await api_client.get_homework(callback.from_user.id, homework_id)
    except ApiError:
        refreshed = None
    text, keyboard = format_homework_attachments_screen(refreshed or item)
    await callback.answer("Файл удалён")
    await _edit_card(callback, text, keyboard)


@router.callback_query(F.data.startswith(EDIT_ATTACHMENT_ADD_CALLBACK_PREFIX))
async def handle_edit_attachment_add(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`➕ Добавить файл` — ждём фото или документ до 10 МБ.

    Из карточки callback несёт хвост `<archive>:<sort>:<page>:<source>`
    (Шаг 29.15): после загрузки файла «Назад» и «Отмена» возвращают в
    карточку, а не в меню правки.
    """
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    from_card = len(parts) >= 6
    archive, sort_by, page, source = _parse_list_context(parts, 2)
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    if len(item.get("attachments") or []) >= MAX_HOMEWORK_ATTACHMENTS:
        await callback.answer(EDIT_ATTACHMENTS_LIMIT_TEXT, show_alert=True)
        return
    await state.clear()
    await state.set_state(HomeworkEditStates.waiting_for_attachment)
    data: dict = {"edit_homework_id": homework_id}
    if from_card:
        data["edit_context"] = {
            "archive": archive,
            "sort_by": sort_by,
            "page": page,
            "source": source,
        }
    await state.update_data(**data)
    await callback.answer()
    await callback.message.answer(
        EDIT_ATTACHMENT_PROMPT, reply_markup=edit_cancel_keyboard(homework_id)
    )


@router.callback_query(F.data.startswith(EDIT_ATTACHMENTS_CALLBACK_PREFIX))
async def handle_edit_attachments_screen(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """`📎 Вложения (N/5)` — экран управления файлами задания."""
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.clear()
    text, keyboard = format_homework_attachments_screen(item)
    await callback.answer()
    await _edit_card(callback, text, keyboard)


@router.callback_query(F.data.startswith(EDIT_CANCEL_CALLBACK_PREFIX))
async def handle_edit_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """`❌ Отмена` на шаге ввода — вернуться в карточку/меню без изменений."""
    data = await state.get_data()
    archive, sort_by, page, source = _edit_context_from_data(data)
    from_card = data.get("edit_context") is not None
    await state.clear()
    homework_id = int(callback.data.split(":", 1)[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await callback.answer(EDIT_CANCELLED_TEXT)
    if from_card:
        await _show_card_message(
            callback, item, archive, sort_by, page, source, edit=True
        )
        return
    text, keyboard = format_homework_edit_menu(item)
    await _edit_card(callback, text, keyboard)


@router.callback_query(F.data.startswith(DELETE_CONFIRM_CALLBACK_PREFIX))
async def handle_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """`🗑 Да, удалить` — удалить задание и вернуть актуальный список."""
    # В callback из карточки после id идёт контекст списка
    # (`<id>:<archive>:<sort>:<page>:<source>`), поэтому режем по всем
    # двоеточиям: `split(":", 1)` оставил бы id вместе с хвостом.
    homework_id = int(callback.data.split(":")[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    try:
        await api_client.delete_homework(callback.from_user.id, homework_id)
    except ApiError as error:
        _log_api_error(error, "delete_homework")
        await callback.answer(_edit_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on delete_homework: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await state.clear()
    await callback.answer(EDIT_DELETE_DONE_TEXT)
    await _edit_message(callback, EDIT_DELETE_DONE_TEXT)
    await _send_homework_list(
        callback.message, include_archived=False, user_id=callback.from_user.id
    )


@router.callback_query(F.data.startswith(DELETE_CANCEL_CALLBACK_PREFIX))
async def handle_delete_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """`❌ Отмена` — назад в карточку (или в меню правки для старого flow)."""
    await state.clear()
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    if len(parts) > 2:
        archive, sort_by, page, source = _parse_list_context(parts, 2)
        item = await _load_item_for_callback(callback, homework_id)
        if item is None:
            return
        await callback.answer()
        await _show_card_message(
            callback, item, archive, sort_by, page, source, edit=True
        )
        return
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    text, keyboard = format_homework_edit_menu(item)
    await callback.answer()
    await _edit_card(callback, text, keyboard)


@router.callback_query(F.data.startswith(DELETE_CALLBACK_PREFIX))
async def handle_delete_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    """`🗑 Удалить` — экран подтверждения (удаление необратимо)."""
    parts = callback.data.split(":")
    homework_id = int(parts[1])
    item = await _fetch_editable_item(callback, homework_id)
    if item is None:
        return
    await state.clear()
    context = ":".join(parts[2:]) if len(parts) > 2 else ""
    text, keyboard = format_homework_delete_confirm(item, context)
    await callback.answer()
    await _edit_card(callback, text, keyboard)


# --- Шаги ввода текста и файла для правки задания ---


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_text),
    F.text,
    _is_not_command,
)
async def handle_edit_text(message: Message, state: FSMContext) -> None:
    """Свободный текст правки → backend edit-draft → preview."""
    text = (message.text or "").strip()
    if not text:
        return
    await _start_edit_draft(message, state, text, [])


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_clarification),
    F.text,
    _is_not_command,
)
async def handle_edit_clarification_text(
    message: Message, state: FSMContext
) -> None:
    """Ответ на уточняющий вопрос: снова edit-draft с clarifications."""
    text = (message.text or "").strip()
    if not text:
        return
    data = await state.get_data()
    raw_text = data.get("edit_raw_text")
    if raw_text is None:
        await state.clear()
        return
    clarifications = [*(data.get("edit_clarifications") or []), text]
    await _start_edit_draft(message, state, str(raw_text), clarifications)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.preview, HomeworkEditStates.manual),
    F.text,
    _is_not_command,
)
async def handle_edit_preview_text(message: Message) -> None:
    """В предпросмотре/ручном fallback текст не заменяет кнопки молча."""
    await message.answer("Выберите действие кнопкой ниже.")


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_subject),
    F.text,
    _is_not_command,
)
async def handle_edit_subject_text(message: Message, state: FSMContext) -> None:
    """Новый предмет текстом; «-» убирает предмет."""
    text = (message.text or "").strip()
    if not text:
        return
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return
    subject = None if text in {"-", "—", "–"} else text
    await _patch_from_message(message, state, homework_id, {"subject": subject})


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_description),
    F.text,
    _is_not_command,
)
async def handle_edit_description_text(
    message: Message, state: FSMContext
) -> None:
    """Новое описание задания: пустое — подсказка без сброса состояния."""
    text = (message.text or "").strip()
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return
    if not text:
        await message.answer(
            EDIT_DESCRIPTION_EMPTY_TEXT,
            reply_markup=edit_cancel_keyboard(homework_id),
        )
        return
    await _patch_from_message(message, state, homework_id, {"description": text})


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_deadline),
    F.text,
    _is_not_command,
)
async def handle_edit_deadline_text(message: Message, state: FSMContext) -> None:
    """Дата текстом; непонятный формат — подсказка без сброса состояния."""
    text = (message.text or "").strip()
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return
    parsed = parse_deadline_input(text)
    if parsed is None:
        await message.answer(
            EDIT_DEADLINE_INVALID_TEXT,
            reply_markup=edit_cancel_keyboard(homework_id),
        )
        return
    await _patch_from_message(
        message,
        state,
        homework_id,
        {"deadline": parsed.isoformat(), "deadline_from_schedule": False},
    )


# --- Ручное заполнение нового ДЗ (fallback без LLM, Шаг 29.5b) ---


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.manual_subject),
    F.text,
    _is_not_command,
)
async def handle_manual_subject_text(message: Message, state: FSMContext) -> None:
    """Предмет ручного черновика; «-» оставляет его пустым."""
    text = (message.text or "").strip()
    if not text:
        return
    data = await state.get_data()
    draft = data.get("draft")
    if draft is None:
        await state.clear()
        return
    updated = dict(draft)
    updated["subject"] = None if text in {"-", "—", "–"} else text
    await _return_to_manual_preview(message, state, updated)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.manual_description),
    F.text,
    _is_not_command,
)
async def handle_manual_description_text(
    message: Message, state: FSMContext
) -> None:
    """Описание обязательно: пустой ввод не сбрасывает шаг."""
    text = (message.text or "").strip()
    if not text:
        await message.answer(
            HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT,
            reply_markup=homework_add_prompt_keyboard(),
        )
        return
    data = await state.get_data()
    draft = data.get("draft")
    if draft is None:
        await state.clear()
        return
    updated = dict(draft)
    updated["description"] = text
    await _return_to_manual_preview(message, state, updated)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.manual_deadline),
    F.text,
    _is_not_command,
)
async def handle_manual_deadline_text(message: Message, state: FSMContext) -> None:
    """Срок ручного черновика: непонятный формат не сбрасывает шаг."""
    text = (message.text or "").strip()
    data = await state.get_data()
    draft = data.get("draft")
    if draft is None:
        await state.clear()
        return
    parsed = parse_deadline_input(text)
    if parsed is None:
        await message.answer(
            HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT,
            reply_markup=homework_add_prompt_keyboard(),
        )
        return
    updated = dict(draft)
    updated["deadline"] = parsed.isoformat()
    updated["deadline_from_schedule"] = False
    await _return_to_manual_preview(message, state, updated)


# --- Нетекстовые сообщения в текстовых FSM-шагах ---
# Состояния, где бот ждёт именно текст, не должны молча игнорировать фото,
# стикер или голосовое: подсказываем формат, НЕ сбрасывая состояние, чтобы
# пользователь мог просто повторить ввод. Состояния, принимающие файлы
# (импорт расписания, вложение, новое ДЗ), сюда не входят.


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkStates.waiting_for_clarification),
    ~F.text,
)
async def handle_clarification_media(message: Message) -> None:
    """Медиа вместо уточнения: просим текст, состояние сохраняем."""
    await message.answer(TEXT_EXPECTED_HINT)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(SearchStates.waiting_for_query),
    ~F.text,
)
async def handle_search_media(message: Message) -> None:
    """Медиа вместо поискового запроса: просим текст, состояние сохраняем."""
    await message.answer(
        TEXT_EXPECTED_HINT, reply_markup=search_cancel_keyboard()
    )


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_subject),
    ~F.text,
)
async def handle_edit_subject_media(message: Message, state: FSMContext) -> None:
    """Медиа вместо нового предмета: просим текст, состояние сохраняем."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    markup = edit_cancel_keyboard(homework_id) if homework_id else None
    await message.answer(TEXT_EXPECTED_HINT, reply_markup=markup)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_description),
    ~F.text,
)
async def handle_edit_description_media(
    message: Message, state: FSMContext
) -> None:
    """Медиа вместо описания: просим текст, состояние сохраняем."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    markup = edit_cancel_keyboard(homework_id) if homework_id else None
    await message.answer(TEXT_EXPECTED_HINT, reply_markup=markup)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_deadline),
    ~F.text,
)
async def handle_edit_deadline_media(message: Message, state: FSMContext) -> None:
    """Медиа вместо даты: просим текст, состояние сохраняем."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    markup = edit_cancel_keyboard(homework_id) if homework_id else None
    await message.answer(TEXT_EXPECTED_HINT, reply_markup=markup)


@router.message(
    F.chat.type == ChatType.PRIVATE,
    StateFilter(HomeworkEditStates.waiting_for_attachment),
    F.photo | F.document,
)
async def handle_edit_attachment_media(
    message: Message, state: FSMContext
) -> None:
    """Фото/документ до 10 МБ → новое вложение задания."""
    data = await state.get_data()
    homework_id = data.get("edit_homework_id")
    if homework_id is None:
        await state.clear()
        return

    attachment, error_text = _extract_attachment(message)
    if error_text is not None:
        await message.answer(error_text)
        return
    if attachment is None:
        await message.answer(UNSUPPORTED_CONTENT_TEXT)
        return

    payload = await _build_attachment_upload(message.bot, attachment)
    if payload is None:
        await message.answer(EDIT_ATTACHMENT_TOO_LARGE_TEXT)
        return

    try:
        await api_client.add_attachment(message.from_user.id, homework_id, payload)
    except ApiError as error:
        _log_api_error(error, "add_attachment")
        await message.answer(_edit_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on add_attachment: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    await state.clear()
    try:
        item = await api_client.get_homework(message.from_user.id, homework_id)
    except ApiError:
        item = None
    if item is None:
        await message.answer(EDIT_STALE_TEXT)
        return
    if data.get("edit_context") is not None:
        archive, sort_by, page, source = _edit_context_from_data(data)
        context = _card_context(archive, sort_by, page, source)
        text, keyboard = format_homework_attachments_screen(
            item,
            back_callback=f"{FILES_BACK_CALLBACK_PREFIX}{homework_id}:{context}",
            delete_callback_prefix=FILES_DELETE_CALLBACK_PREFIX,
            context=context,
        )
    else:
        text, keyboard = format_homework_attachments_screen(item)
    await message.answer("Файл добавлен")
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


async def _build_attachment_upload(bot, attachment: dict) -> dict | None:
    """Payload для `POST /homework/{id}/attachments`; None — файл больше 10 МБ.

    Telegram `file_id` остаётся всегда, а байты добавляем только для форматов
    из белого списка хранилища и в пределах лимита — так файл из бота виден и
    в Mini App. Сбой скачивания не критичен: вложение сохранится по file_id.
    """
    payload: dict = {
        "telegram_file_id": attachment.get("telegram_file_id"),
        "file_type": attachment.get("file_type"),
    }
    file_size = attachment.get("file_size")
    if isinstance(file_size, int) and file_size > MAX_STORED_ATTACHMENT_SIZE:
        return None

    file_id = attachment.get("telegram_file_id")
    if not file_id or not _is_storable_attachment(attachment):
        return payload

    try:
        data = await _download_attachment_bytes(bot, file_id)
    except Exception:  # noqa: BLE001 — падение скачивания не критично
        logger.warning(
            "Failed to download attachment %s, saving file_id only",
            file_id,
            exc_info=True,
        )
        return payload
    if not data:
        return payload
    if len(data) > MAX_STORED_ATTACHMENT_SIZE:
        return None

    payload["file_base64"] = base64.b64encode(data).decode("ascii")
    if attachment.get("mime_type"):
        payload["mime_type"] = attachment["mime_type"]
    if attachment.get("file_name"):
        payload["filename"] = attachment["file_name"]
    return payload
