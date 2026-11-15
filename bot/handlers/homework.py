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
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    format_deadline,
    format_homework_draft,
    format_homework_list,
    format_search_results,
)
from bot.keyboards import (
    empty_keyboard,
    homework_confirmation_keyboard,
    onboarding_keyboard,
    search_cancel_keyboard,
)
from bot.states import HomeworkStates, SearchStates

logger = logging.getLogger("miracle.bot.homework")

router = Router(name="homework")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
STALE_CONFIRMATION_TEXT = "Это подтверждение устарело, отправьте задание заново"
CLARIFICATION_PROMPT_TEXT = "Напишите уточнение: предмет, дату или что уточнить."
CANCELLED_TEXT = "Отменено, задание не записано"
CLARIFICATION_LIMIT_TEXT = (
    "Слишком много уточнений. Подтвердите черновик или отправьте задание заново."
)
SEARCH_PROMPT_TEXT = "Введите слово или фразу для поиска по заданиям:"
SEARCH_EMPTY_QUERY_TEXT = "Введите непустой запрос: слово или фразу."
SEARCH_CANCELLED_TEXT = "Поиск отменён."

# Сколько раундов уточнения допускаем на один черновик. Каждый раунд — это
# повторный разбор в LLM, а в промпт уходит исходный текст плюс ВЕСЬ список
# уточнений, поэтому без предела пользователь мог бы гонять «Уточнить» вечно.
MAX_CLARIFICATION_ROUNDS = 5


async def _is_not_command(message: Message) -> bool:
    """Пропустить дальше только свободный текст, а не команду (/list, /start)."""
    text = (message.text or "").lstrip()
    return not text.startswith("/")


def _describe(result: dict) -> str:
    """Короткое описание задания в формате «[предмет] описание»."""
    subject = result.get("subject")
    description = result.get("description") or ""
    if subject:
        return f"[{subject}] {description}".strip()
    return description


def _format_saved_result(result: dict) -> str:
    """Собрать ответ на подтверждённый черновик."""
    description = _describe(result)
    deadline = format_deadline(result.get("deadline"))
    suffix = "Срок не указан" if deadline is None else f"Срок: {deadline}"
    if result.get("is_duplicate"):
        return f"Это задание уже есть: {description}. {suffix}"
    return f"Записал: {description}. {suffix}"


def _api_error_text(error: ApiError) -> tuple[str, InlineKeyboardMarkup | None]:
    """Текст и клавиатура для ошибки бэкенда — один набор на все хендлеры."""
    if error.status_code == 404:
        return "Сначала нажмите /start", None
    if error.status_code == 400:
        return "Вы ещё не в группе.", onboarding_keyboard()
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


async def _start_draft(
    message: Message,
    state: FSMContext,
    raw_text: str,
    clarifications: list[str],
) -> None:
    """Разобрать текст и показать предпросмотр с кнопками подтверждения.

    Состояние выставляется ТОЛЬКО при успешном разборе. При ошибке состояние
    сбрасывается: иначе после неудачного уточнения пользователь залип бы в
    `waiting_for_clarification`, а черновика для подтверждения у него нет.
    Предпросмотр отправляется до записи состояния: id этого сообщения хранится
    в FSM (`draft_message_id`) и отличает кнопки актуального черновика от кнопок
    предыдущего.
    """
    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        draft = await api_client.draft_homework(
            message.from_user.id, raw_text, clarifications
        )
    except ApiError as error:
        await state.clear()
        await _handle_api_error(message, error, "draft_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        await state.clear()
        logger.warning("Backend unavailable on draft_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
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
        format_homework_draft(draft),
        parse_mode="HTML",
        reply_markup=homework_confirmation_keyboard(),
    )
    await state.set_state(HomeworkStates.confirming)
    await state.update_data(
        raw_text=raw_text,
        clarifications=clarifications,
        draft=draft,
        draft_message_id=sent.message_id,
    )


async def _confirm_draft(
    callback: CallbackQuery,
    state: FSMContext,
    draft: dict,
    raw_text: str,
) -> None:
    """Сохранить подтверждённый черновик.

    При ошибке состояние НЕ сбрасывается: предпросмотр и кнопки остаются на
    месте, поэтому «Всё верно» можно нажать ещё раз.
    """
    try:
        result = await api_client.save_homework(
            callback.from_user.id,
            raw_text,
            draft.get("subject"),
            draft.get("description"),
            draft.get("deadline"),
            # Бэкенд отдаёт id существующего задания только если он есть в
            # ответе черновика; иначе None — сохраняем как новое.
            draft.get("duplicate_of_id"),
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
    await _edit_message(callback, _format_saved_result(result))


async def _send_homework_list(message: Message, include_archived: bool) -> None:
    """Показать список ДЗ (актуальные или с архивом) с кнопкой переключения."""
    user_id = message.from_user.id
    try:
        items = await api_client.list_homework(user_id, include_archived)
    except ApiError as error:
        await _handle_api_error(message, error, "list_homework")
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await message.answer(
            "Вы ещё не в группе.",
            reply_markup=onboarding_keyboard(),
        )
        return

    text, keyboard = format_homework_list(
        items,
        user_id,
        include_archived=include_archived,
        show_archive_toggle=True,
    )
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.message(Command("list"))
async def handle_list(message: Message) -> None:
    """Показать отсортированный список ДЗ группы (по предметам).

    По умолчанию — только актуальные: архив открывается кнопкой внизу
    (`list:archive:1`), а не смешивается со свежими заданиями.
    """
    await _send_homework_list(message, include_archived=False)


@router.callback_query(F.data.startswith("list:archive:"))
async def handle_archive_toggle(callback: CallbackQuery) -> None:
    """Переключить список между актуальными заданиями и архивом."""
    include_archived = callback.data.rsplit(":", 1)[-1] == "1"
    user_id = callback.from_user.id

    try:
        items = await api_client.list_homework(user_id, include_archived)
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
            callback, "Вы ещё не в группе.", onboarding_keyboard()
        )
        return

    text, keyboard = format_homework_list(
        items,
        user_id,
        include_archived=include_archived,
        show_archive_toggle=True,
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


async def _send_search_results(message: Message, query: str) -> None:
    """Найти задания по запросу и показать результаты."""
    user_id = message.from_user.id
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
            "Вы ещё не в группе.",
            reply_markup=onboarding_keyboard(),
        )
        return

    text, keyboard = format_search_results(items, user_id, query)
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
        await _send_search_results(message, query)
        return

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
            "Вы ещё не в группе.",
            reply_markup=onboarding_keyboard(),
        )
        return

    await state.set_state(SearchStates.waiting_for_query)
    await message.answer(SEARCH_PROMPT_TEXT, reply_markup=search_cancel_keyboard())


@router.callback_query(F.data == "search:cancel")
async def handle_search_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    """Отменить ожидание поискового запроса."""
    await state.clear()
    await callback.answer()
    await _edit_message(callback, SEARCH_CANCELLED_TEXT)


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
        await _start_draft(message, state, text, [])
        return

    clarifications = [*(data.get("clarifications") or []), text]
    await _start_draft(message, state, raw_text, clarifications)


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

    await state.clear()
    await _send_search_results(message, text)


@router.message(F.chat.type == ChatType.PRIVATE, StateFilter(None), ~F.text)
async def handle_unsupported_content(message: Message) -> None:
    """Фото/видео/документы пока не поддерживаем — просим текст."""
    await message.answer("Пока принимаю только текст.")


@router.callback_query(F.data.startswith("hw:"))
async def handle_homework_callback(callback: CallbackQuery, state: FSMContext) -> None:
    """Кнопки подтверждения черновика: сохранить, уточнить, отменить."""
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    draft = data.get("draft")
    raw_text = data.get("raw_text")

    if draft is None or raw_text is None:
        # Кнопка от старого черновика: состояние уже сброшено или бот
        # перезапускался (MemoryStorage). Сохранять нечего.
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return

    if not _is_current_draft_message(callback, data):
        # Кнопка нажата на предыдущем предпросмотре (бот уже прислал новый).
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)
        return

    if action == "confirm":
        await _confirm_draft(callback, state, draft, raw_text)
    elif action == "clarify":
        clarifications = data.get("clarifications") or []
        if len(clarifications) >= MAX_CLARIFICATION_ROUNDS:
            # Черновик не трогаем: подтвердить его всё ещё можно, а вот новый
            # раунд уточнения не начинаем — иначе промпт растёт без предела.
            await callback.answer(CLARIFICATION_LIMIT_TEXT, show_alert=True)
            return
        await state.set_state(HomeworkStates.waiting_for_clarification)
        await callback.answer()
        await callback.message.answer(CLARIFICATION_PROMPT_TEXT)
    elif action == "cancel":
        await state.clear()
        await callback.answer()
        await _edit_message(callback, CANCELLED_TEXT)
    else:
        await callback.answer(STALE_CONFIRMATION_TEXT, show_alert=True)


@router.callback_query(F.data.startswith("toggle:"))
async def handle_toggle(callback: CallbackQuery) -> None:
    """Отметить/снять отметку выполнения и обновить сообщение со списком."""
    homework_id = int(callback.data.split(":", 1)[1])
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

    items = await api_client.list_homework(callback.from_user.id)
    if items is None:
        return
    text, keyboard = format_homework_list(items, callback.from_user.id)
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — это не ошибка.
        if "message is not modified" not in str(error):
            raise
