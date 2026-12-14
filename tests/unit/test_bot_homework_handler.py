"""Тесты хендлеров приёма ДЗ и списка (bot/handlers/homework.py).

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` с роутерами онбординга и ДЗ — это проверяет, что
`StateFilter` и порядок роутеров не ломают ни ввод инвайт-кода, ни диалог
подтверждения.
"""

from __future__ import annotations

import base64

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from bot import api_client
from bot.api_client import ApiError
from bot.handlers.homework import (
    ATTACHMENTS_LIMIT_TEXT,
    ATTACHMENT_CAPTION_PROMPT_TEXT,
    ATTACHMENT_TOO_LARGE_TEXT,
    MAX_ATTACHMENTS,
    MAX_ATTACHMENT_SIZE,
    MAX_CLARIFICATION_ROUNDS,
    MAX_STORED_ATTACHMENT_SIZE,
)
from bot.formatting import (
    EDIT_ATTACHMENT_TOO_LARGE_TEXT,
    EDIT_DELETE_DONE_TEXT,
    EDIT_DESCRIPTION_EMPTY_TEXT,
    EDIT_DEADLINE_INVALID_TEXT,
    EDIT_NOT_ALLOWED_TEXT,
    EDIT_STALE_TEXT,
    TEXT_EXPECTED_HINT,
)
from bot.handlers.start import MENU_HINT_TEXT
from bot_shared.texts import (
    GENERIC_ERROR_TEXT,
    HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT,
    HOMEWORK_EDIT_PREVIEW_HEADER,
    HOMEWORK_EDIT_PROMPT_TEXT,
    HOMEWORK_EDIT_STALE_PREVIEW_TEXT,
    HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT,
    HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT,
    HOMEWORK_MANUAL_SUBJECT_PROMPT,
    SEARCH_EMPTY_QUERY_TEXT,
    SEARCH_EMPTY_RESULTS_TEXT,
    SEARCH_PROMPT_TEXT,
)
from bot.keyboards import BTN_GROUP, BTN_HOMEWORK, BTN_SCHEDULE, BTN_SEARCH
from bot.states import HomeworkEditStates, HomeworkStates, SearchStates
from tests.unit.conftest import (
    document_object,
    feed_callback,
    feed_message,
    photo_sizes,
)

# Ответ POST /homework/draft (HomeworkDraftOut).
DRAFT = {
    "subject": "Математика",
    "description": "№5, стр. 12",
    "deadline": "2026-10-05",
    "needs_clarification": False,
    "clarification_question": None,
    "is_duplicate": False,
    "duplicate_description": None,
}

# Ответ POST /homework (HomeworkOut).
SAVED = {
    "id": 7,
    "subject": "Математика",
    "description": "№5, стр. 12",
    "deadline": "2026-10-05",
    "needs_clarification": False,
    "clarification_question": None,
    "is_duplicate": False,
}

HOMEWORK_ITEMS = [
    {
        "id": 7,
        "subject": "Математика",
        "description": "№5",
        "deadline": "2026-10-05",
        "completed_by": [],
    },
    {
        "id": 8,
        "subject": "Физика",
        "description": "параграф 3",
        "deadline": None,
        "completed_by": [],
    },
]


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


@pytest.fixture(autouse=True)
def _default_group(monkeypatch: pytest.MonkeyPatch):
    """По умолчанию у участника ЕСТЬ право публикации.

    Хендлеры ДЗ спрашивают `GET /groups/me` перед разбором (Шаг 23.2), чтобы
    выбрать область черновика. Без этой заглушки любой тест свободного текста
    уходил бы в сеть. Тесты про личные задания переопределяют её сами.
    """

    async def fake_group(user_id: int) -> dict:
        return {
            "id": 1,
            "invite_code": "ABCDEFG",
            "posting_policy": "everyone",
            "is_owner": False,
            "can_post": True,
        }

    _patch(monkeypatch, get_my_group=fake_group)

    async def fake_list(
        user_id: int,
        include_archived: bool = False,
        sort_by: str | None = None,
        scope: str | None = None,
        **kwargs,
    ) -> list[dict]:
        return HOMEWORK_ITEMS

    _patch(monkeypatch, list_homework=fake_list)
    return fake_group


async def _state(dp, bot, user_id: int):
    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    return await dp.fsm.storage.get_state(key)


def _buttons(markup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]


def _draft_message_id(session_fake) -> int:
    """id последнего отправленного ботом сообщения — на нём и живут кнопки.

    Кнопки подтверждения привязаны к конкретному предпросмотру, поэтому нажимать
    их в тестах нужно «на том же сообщении», иначе сработает защита от устаревших
    кнопок (см. `_is_current_draft_message`).
    """
    return session_fake.sent[-1]["message_id"]


@pytest.fixture
def draft_and_save(monkeypatch):
    """Моки черновика и сохранения + журналы вызовов."""
    draft_calls: list[tuple] = []
    save_calls: list[tuple] = []

    async def fake_draft(user_id, raw_text, clarifications=None, scope="group"):
        draft_calls.append((user_id, raw_text, list(clarifications or [])))
        return DRAFT

    async def fake_save(
        user_id,
        raw_text,
        subject,
        description,
        deadline,
        duplicate_of_id=None,
        attachments=None,
        deadline_from_schedule=False,
        scope="group",
    ):
        save_calls.append(
            (
                user_id,
                raw_text,
                subject,
                description,
                deadline,
                duplicate_of_id,
                list(attachments or []),
                deadline_from_schedule,
            )
        )
        return SAVED

    _patch(monkeypatch, draft_homework=fake_draft, save_homework=fake_save)
    return draft_calls, save_calls


# --- предпросмотр черновика ---


@pytest.mark.anyio
async def test_text_shows_draft_preview_and_saves_nothing(
    dp, bot, session_fake, draft_and_save
) -> None:
    draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "матан №5 стр 12 до 5 октября", 2001)

    assert draft_calls == [(2001, "матан №5 стр 12 до 5 октября", [])]
    # Главное: черновик в базу не пишется, пока не нажата кнопка.
    assert save_calls == []

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert "Понял так:" in last["text"]
    assert "Математика" in last["text"]
    assert "№5, стр. 12" in last["text"]
    assert "05.10" in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "homework.add.preview.scope",
        "homework.add.preview.confirm",
        "homework.add.preview.cancel",
        "homework.add.preview.clarify",
    ]
    # Перед разбором бот показывает «печатает».
    assert session_fake.actions and session_fake.actions[-1]["action"] == "typing"
    assert await _state(dp, bot, 2001) == HomeworkStates.confirming


@pytest.mark.anyio
async def test_draft_without_deadline_says_not_set(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        return {**DRAFT, "deadline": None}

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2002)

    assert "Срок: не указан" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_draft_without_subject_shows_placeholder_and_question(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        return {
            **DRAFT,
            "subject": None,
            "needs_clarification": True,
            "clarification_question": "какой предмет?",
        }

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "прочитать параграф", 2003)

    text = session_fake.sent[-1]["text"]
    assert "Предмет: предмет не определён" in text
    assert "какой предмет?" in text


@pytest.mark.anyio
async def test_draft_duplicate_warns_about_existing(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        return {
            **DRAFT,
            "is_duplicate": True,
            "duplicate_description": "Стр. 10, №5",
        }

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2004)

    assert "Похоже, это уже было: Стр. 10, №5" in session_fake.sent[-1]["text"]
    # У дубликата — явный выбор: пропустить или добавить ещё одно.
    assert _buttons(session_fake.sent[-1]["reply_markup"]) == [
        "homework.add.preview.scope",
        "homework.add.preview.duplicate.skip",
        "homework.add.preview.duplicate.force",
        "homework.add.preview.clarify",
        "homework.add.preview.cancel",
    ]


@pytest.mark.anyio
async def test_dup_skip_does_not_call_backend_and_clears_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    save_calls: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        return {**DRAFT, "is_duplicate": True, "duplicate_of_id": 99}

    async def fake_save(*args, **kwargs) -> dict:
        save_calls.append(args)
        return SAVED

    _patch(monkeypatch, draft_homework=fake_draft, save_homework=fake_save)

    await feed_message(dp, bot, "матан №5", 2014)
    await feed_callback(
        dp, bot, "hw:dup_skip", 2014, message_id=_draft_message_id(session_fake)
    )

    assert save_calls == []
    assert await _state(dp, bot, 2014) is None
    # «Не добавлять» уводит в список, а не оставляет тупиковый текст.
    assert "Математика" in session_fake.edits[-1]["text"]
    assert "дубликат" not in session_fake.edits[-1]["text"].casefold()


# --- подтверждение ---


@pytest.mark.anyio
async def test_confirm_saves_draft_fields_and_clears_state(
    dp, bot, session_fake, draft_and_save
) -> None:
    _draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "матан №5", 2005)
    await feed_callback(
        dp, bot, "hw:confirm", 2005, message_id=_draft_message_id(session_fake)
    )

    assert save_calls == [
        (
            2005,
            "матан №5",
            "Математика",
            "№5, стр. 12",
            "2026-10-05",
            None,
            [],
            False,
        )
    ]
    assert await _state(dp, bot, 2005) is None
    # После сохранения открывается карточка нового задания.
    card = session_fake.edits[-1]["text"]
    assert "📋 Задание" in card
    assert "Предмет: Математика" in card
    assert "Описание: №5, стр. 12" in card
    assert "05.10.2026" in card
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard != []


@pytest.mark.anyio
async def test_confirm_sends_deadline_from_schedule_flag(
    dp, bot, session_fake, draft_and_save, monkeypatch
) -> None:
    """Флаг «срок по расписанию» едет обратно в confirm, а не теряется."""
    _draft_calls, save_calls = draft_and_save

    async def fake_draft(*args, **kwargs) -> dict:
        return {**DRAFT, "deadline_from_schedule": True}

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2006)
    await feed_callback(
        dp, bot, "hw:confirm", 2006, message_id=_draft_message_id(session_fake)
    )

    assert save_calls[0][7] is True


@pytest.mark.anyio
async def test_confirm_reports_existing_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT

    async def fake_save(*args, **kwargs) -> dict:
        return {**SAVED, "is_duplicate": True}

    _patch(monkeypatch, draft_homework=fake_draft, save_homework=fake_save)

    await feed_message(dp, bot, "матан №5", 2006)
    await feed_callback(
        dp, bot, "hw:confirm", 2006, message_id=_draft_message_id(session_fake)
    )

    # Карточка остаётся карточкой и для уже существующего задания.
    assert "📋 Задание" in session_fake.edits[-1]["text"]
    assert "Описание: №5, стр. 12" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_confirm_for_duplicate_creates_new_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    """«➕ Добавить всё равно» не отправляет duplicate_of_id.

    Иначе бэкенд вернул бы существующее задание, и явный выбор пользователя
    создать новое ничего бы не изменил.
    """
    saved: list[tuple] = []

    async def fake_draft(*args, **kwargs) -> dict:
        return {**DRAFT, "is_duplicate": True, "duplicate_of_id": 99}

    async def fake_save(*args, **kwargs) -> dict:
        saved.append(args)
        return SAVED

    _patch(monkeypatch, draft_homework=fake_draft, save_homework=fake_save)

    await feed_message(dp, bot, "матан №5", 2007)
    await feed_callback(
        dp, bot, "hw:confirm", 2007, message_id=_draft_message_id(session_fake)
    )

    assert saved[0][5] is None


# --- уточнение ---


@pytest.mark.anyio
async def test_clarify_asks_and_reparses_with_original_text(
    dp, bot, session_fake, draft_and_save
) -> None:
    draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "стр 5", 2008)
    await feed_callback(
        dp, bot, "hw:clarify", 2008, message_id=_draft_message_id(session_fake)
    )

    assert (
        session_fake.sent[-1]["text"]
        == "Напишите уточнение: предмет, дату или что уточнить."
    )
    assert await _state(dp, bot, 2008) == HomeworkStates.waiting_for_clarification

    await feed_message(dp, bot, "это математика", 2008, update_id=3)

    # Повторный разбор идёт с ИСХОДНЫМ текстом и накопленными уточнениями.
    assert draft_calls == [
        (2008, "стр 5", []),
        (2008, "стр 5", ["это математика"]),
    ]
    assert save_calls == []
    assert "Понял так:" in session_fake.sent[-1]["text"]
    # После нового предпросмотра снова ждём кнопку, а не текст.
    assert await _state(dp, bot, 2008) == HomeworkStates.confirming


@pytest.mark.anyio
async def test_clarifications_accumulate_across_rounds(
    dp, bot, session_fake, draft_and_save
) -> None:
    draft_calls, _save_calls = draft_and_save

    await feed_message(dp, bot, "стр 5", 2009)
    await feed_callback(
        dp, bot, "hw:clarify", 2009, message_id=_draft_message_id(session_fake)
    )
    await feed_message(dp, bot, "это математика", 2009, update_id=3)
    await feed_callback(
        dp,
        bot,
        "hw:clarify",
        2009,
        update_id=4,
        message_id=_draft_message_id(session_fake),
    )
    await feed_message(dp, bot, "до пятницы", 2009, update_id=5)

    assert draft_calls[-1] == (
        2009,
        "стр 5",
        ["это математика", "до пятницы"],
    )


@pytest.mark.anyio
async def test_draft_error_during_clarification_does_not_stick(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Ошибка на повторном разборе не оставляет пользователя в ожидании."""
    calls: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        calls.append(args)
        if len(calls) == 1:
            return DRAFT
        raise ApiError(500, "backend is down")

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "стр 5", 2010)
    await feed_callback(
        dp, bot, "hw:clarify", 2010, message_id=_draft_message_id(session_fake)
    )
    await feed_message(dp, bot, "это математика", 2010, update_id=3)

    # Ошибка LLM на уточнении не тупик: открывается ручное заполнение с уже
    # разобранными полями, состояние остаётся рабочим.
    assert "Не удалось распознать задание" in session_fake.sent[-1]["text"]
    assert "Предмет: Математика" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 2010) == HomeworkStates.confirming


# --- отмена ---


@pytest.mark.anyio
async def test_cancel_clears_state_and_saves_nothing(
    dp, bot, session_fake, draft_and_save
) -> None:
    _draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "матан №5", 2011)
    await feed_callback(
        dp, bot, "hw:cancel", 2011, message_id=_draft_message_id(session_fake)
    )

    assert save_calls == []
    assert await _state(dp, bot, 2011) is None
    # «Отмена» возвращает к списку, ничего не записывая.
    assert "Математика" in session_fake.edits[-1]["text"]
    assert "Отменено" not in session_fake.edits[-1]["text"]


# --- устаревшие кнопки ---


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["confirm", "clarify"])
async def test_stale_button_shows_alert(
    dp, bot, session_fake, draft_and_save, action: str
) -> None:
    """Кнопка без черновика в FSM (бот перезапускался) — только алерт.

    Предпросмотра в этом тесте нет вообще, поэтому id сообщения не важен.
    """
    _draft_calls, save_calls = draft_and_save

    await feed_callback(dp, bot, f"hw:{action}", 2012)

    assert (
        session_fake.answered[-1]["text"]
        == "Это подтверждение устарело, отправьте задание заново"
    )
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []
    assert save_calls == []


@pytest.mark.anyio
async def test_cancel_without_draft_opens_list(
    dp, bot, session_fake, draft_and_save
) -> None:
    """«Отмена» без черновика (приглашение «Добавить») выводит в список."""
    _draft_calls, save_calls = draft_and_save

    await feed_callback(dp, bot, "hw:cancel", 2015)

    assert save_calls == []
    assert "Математика" in session_fake.edits[-1]["text"]


# --- ручное заполнение без LLM (Шаг 29.5b) ---


async def _open_manual_fallback(dp, bot, session_fake, user_id: int) -> int:
    """Отправить задание при недоступной LLM и вернуть id предпросмотра."""
    await feed_message(dp, bot, "матан №5", user_id)
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming
    assert "Не удалось распознать задание" in session_fake.sent[-1]["text"]
    return _draft_message_id(session_fake)


@pytest.mark.anyio
async def test_manual_fallback_fill_fields_and_confirm(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Ручной режим: поля правятся, затем задание сохраняется без LLM."""
    user_id = 2201
    save_calls: list[tuple] = []

    async def failing_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    async def fake_save(
        user_id,
        raw_text,
        subject,
        description,
        deadline,
        duplicate_of_id=None,
        attachments=None,
        deadline_from_schedule=False,
        scope="group",
    ):
        save_calls.append(
            (
                subject,
                description,
                deadline,
                duplicate_of_id,
                list(attachments or []),
            )
        )
        return SAVED

    _patch(
        monkeypatch, draft_homework=failing_draft, save_homework=fake_save
    )
    preview_id = await _open_manual_fallback(dp, bot, session_fake, user_id)

    await feed_callback(
        dp,
        bot,
        "homework.add.manual.subject",
        user_id,
        update_id=3,
        message_id=preview_id,
    )
    assert await _state(dp, bot, user_id) == HomeworkStates.manual_subject
    assert session_fake.sent[-1]["text"] == HOMEWORK_MANUAL_SUBJECT_PROMPT

    await feed_message(dp, bot, "Физика", user_id, update_id=4)
    assert "Предмет: Физика" in session_fake.edits[-1]["text"]
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    await feed_callback(
        dp,
        bot,
        "homework.add.manual.deadline",
        user_id,
        update_id=5,
        message_id=preview_id,
    )
    await feed_message(dp, bot, "01.11.2026", user_id, update_id=6)
    assert "Срок: 01.11" in session_fake.edits[-1]["text"]

    await feed_callback(
        dp,
        bot,
        "homework.add.manual.deadline.none",
        user_id,
        update_id=7,
        message_id=preview_id,
    )
    assert "Срок: не указан" in session_fake.edits[-1]["text"]
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    await feed_callback(
        dp,
        bot,
        "homework.add.preview.confirm",
        user_id,
        update_id=8,
        message_id=preview_id,
    )

    assert save_calls == [("Физика", "матан №5", None, None, [])]
    assert await _state(dp, bot, user_id) is None
    assert "📋 Задание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_manual_description_input_rejects_empty_text(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def failing_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    _patch(monkeypatch, draft_homework=failing_draft)
    user_id = 2202
    preview_id = await _open_manual_fallback(dp, bot, session_fake, user_id)

    await feed_callback(
        dp,
        bot,
        "homework.add.manual.description",
        user_id,
        update_id=3,
        message_id=preview_id,
    )
    await feed_message(dp, bot, "   ", user_id, update_id=4)

    assert (
        session_fake.sent[-1]["text"]
        == HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT
    )
    assert await _state(dp, bot, user_id) == HomeworkStates.manual_description


@pytest.mark.anyio
async def test_manual_deadline_invalid_text_keeps_step(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def failing_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    _patch(monkeypatch, draft_homework=failing_draft)
    user_id = 2203
    preview_id = await _open_manual_fallback(dp, bot, session_fake, user_id)

    await feed_callback(
        dp,
        bot,
        "homework.add.manual.deadline",
        user_id,
        update_id=3,
        message_id=preview_id,
    )
    await feed_message(dp, bot, "не дата", user_id, update_id=4)

    assert (
        session_fake.sent[-1]["text"] == HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT
    )
    assert await _state(dp, bot, user_id) == HomeworkStates.manual_deadline


@pytest.mark.anyio
async def test_manual_confirm_without_description_does_not_save(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Пустое описание — понятная подсказка и никакой частичной записи."""
    save_calls: list = []

    async def failing_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    async def fake_save(*args, **kwargs) -> dict:
        save_calls.append(args)
        return SAVED

    _patch(
        monkeypatch, draft_homework=failing_draft, save_homework=fake_save
    )
    user_id = 2204
    preview_id = await _open_manual_fallback(dp, bot, session_fake, user_id)

    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    data = await dp.fsm.storage.get_data(key)
    await dp.fsm.storage.set_data(
        key,
        {**data, "draft": {**data["draft"], "description": ""}},
    )

    await feed_callback(
        dp,
        bot,
        "homework.add.preview.confirm",
        user_id,
        update_id=3,
        message_id=preview_id,
    )

    assert save_calls == []
    assert (
        session_fake.answered[-1]["text"]
        == HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT
    )
    assert session_fake.answered[-1]["show_alert"] is True
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming


@pytest.mark.anyio
async def test_manual_fallback_keeps_attachment_and_saves_it(
    dp, bot, session_fake, monkeypatch
) -> None:
    attachments_seen: list[list] = []

    async def failing_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    async def fake_save(*args, **kwargs) -> dict:
        attachments_seen.append(list(kwargs.get("attachments") or []))
        return SAVED

    _patch(
        monkeypatch, draft_homework=failing_draft, save_homework=fake_save
    )
    user_id = 2205

    await feed_message(
        dp, bot, None, user_id, photo=photo_sizes(), caption="матан №5"
    )
    assert "Вложения: 1 шт." in session_fake.sent[-1]["text"]
    preview_id = _draft_message_id(session_fake)

    await feed_callback(
        dp,
        bot,
        "homework.add.preview.confirm",
        user_id,
        update_id=3,
        message_id=preview_id,
    )

    assert attachments_seen == [[PHOTO_ATTACHMENT]]


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["confirm", "clarify", "cancel"])
async def test_button_on_previous_draft_message_shows_alert(
    dp, bot, session_fake, draft_and_save, action: str
) -> None:
    """Кнопка ПРЕДЫДУЩЕГО предпросмотра не трогает новый черновик.

    После «Уточнить» бот присылает новый предпросмотр, а старое сообщение
    остаётся в чате с живыми на вид кнопками. Без сверки id нажатие на нём
    сохранило бы (или отменило) черновик, которого на этом сообщении нет.
    """
    draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "стр 5", 2013)
    previous_message_id = _draft_message_id(session_fake)
    await feed_callback(
        dp, bot, "hw:clarify", 2013, message_id=previous_message_id
    )
    await feed_message(dp, bot, "это математика", 2013, update_id=3)
    current_message_id = _draft_message_id(session_fake)
    assert current_message_id != previous_message_id
    drafts_before = len(draft_calls)

    await feed_callback(
        dp, bot, f"hw:{action}", 2013, update_id=4, message_id=previous_message_id
    )

    assert (
        session_fake.answered[-1]["text"]
        == "Это подтверждение устарело, отправьте задание заново"
    )
    assert session_fake.answered[-1]["show_alert"] is True
    assert save_calls == []
    assert session_fake.edits == []
    assert len(draft_calls) == drafts_before
    assert await _state(dp, bot, 2013) == HomeworkStates.confirming

    # Новый черновик цел: на своём сообщении та же кнопка срабатывает.
    await feed_callback(
        dp, bot, "hw:confirm", 2013, update_id=5, message_id=current_message_id
    )
    assert len(save_calls) == 1


@pytest.mark.anyio
async def test_clarification_rounds_are_capped(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Число раундов уточнения ограничено: промпт растёт со всем списком."""
    draft_calls, save_calls = draft_and_save
    user_id = 2014

    await feed_message(dp, bot, "стр 5", user_id)
    for round_number in range(1, MAX_CLARIFICATION_ROUNDS + 1):
        await feed_callback(
            dp,
            bot,
            "hw:clarify",
            user_id,
            update_id=100 + round_number * 2,
            message_id=_draft_message_id(session_fake),
        )
        await feed_message(
            dp,
            bot,
            f"уточнение {round_number}",
            user_id,
            update_id=101 + round_number * 2,
        )

    # Первый разбор плюс предельное число повторных.
    assert len(draft_calls) == 1 + MAX_CLARIFICATION_ROUNDS
    assert draft_calls[-1][2] == [
        f"уточнение {number}"
        for number in range(1, MAX_CLARIFICATION_ROUNDS + 1)
    ]

    # Следующий «Уточнить» новый раунд не начинает: лимит исчерпан, поэтому
    # открывается ручное заполнение с уже разобранными полями.
    await feed_callback(
        dp,
        bot,
        "hw:clarify",
        user_id,
        update_id=300,
        message_id=_draft_message_id(session_fake),
    )

    assert "Не удалось распознать задание" in session_fake.edits[-1]["text"]
    assert len(draft_calls) == 1 + MAX_CLARIFICATION_ROUNDS
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    # Уже разобранное всё ещё можно подтвердить.
    await feed_callback(
        dp,
        bot,
        "hw:confirm",
        user_id,
        update_id=301,
        message_id=_draft_message_id(session_fake),
    )
    assert len(save_calls) == 1


# --- ошибки бэкенда ---


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (404, "Сначала нажмите /start"),
        (400, "Вы не в группе. Создайте её или присоединитесь по коду."),
        (403, "У вас нет права добавлять задания"),
    ],
)
async def test_draft_api_error_messages(
    dp, bot, session_fake, monkeypatch, status: int, expected: str
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(status, "backend says no")

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2020 + status)

    assert expected in session_fake.sent[-1]["text"]
    if status == 400:
        # Для «не в группе» показываем клавиатуру онбординга.
        assert session_fake.sent[-1]["reply_markup"] is not None
    # Состояние не залипает: подтверждать нечего.
    assert await _state(dp, bot, 2020 + status) is None


@pytest.mark.anyio
async def test_draft_server_error_opens_manual_fallback(
    dp, bot, session_fake, monkeypatch
) -> None:
    """500/502/503 от LLM не теряют текст: открывается ручное заполнение."""
    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "llm is down")

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2031)

    text = session_fake.sent[-1]["text"]
    assert "Не удалось распознать задание. Заполните поля вручную." in text
    assert "матан №5" in text
    buttons = _buttons(session_fake.sent[-1]["reply_markup"])
    assert "homework.add.manual.description" in buttons
    assert "homework.add.preview.confirm" in buttons
    assert await _state(dp, bot, 2031) == HomeworkStates.confirming


@pytest.mark.anyio
async def test_draft_connect_error_opens_manual_fallback(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_draft(*args, **kwargs) -> dict:
        raise httpx.ConnectError("connection refused")

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2030)

    assert "Не удалось распознать задание" in session_fake.sent[-1]["text"]
    assert "матан №5" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 2030) == HomeworkStates.confirming


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (404, "Сначала нажмите /start"),
        (403, "У вас нет права добавлять задания"),
        (500, "Сервис временно недоступен"),
    ],
)
async def test_confirm_api_error_keeps_draft_for_retry(
    dp, bot, session_fake, draft_and_save, monkeypatch, status: int, expected: str
) -> None:
    """Ошибка сохранения оставляет предпросмотр: кнопку можно нажать снова."""
    draft_calls, _save_calls = draft_and_save

    async def failing_save(*args, **kwargs) -> dict:
        raise ApiError(status, "backend says no")

    _patch(monkeypatch, save_homework=failing_save)

    await feed_message(dp, bot, "матан №5", 2040 + status)
    await feed_callback(
        dp,
        bot,
        "hw:confirm",
        2040 + status,
        message_id=_draft_message_id(session_fake),
    )

    assert expected in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 2040 + status) == HomeworkStates.confirming
    assert session_fake.edits == []
    assert draft_calls  # черновик был, повторный разбор не потребовался


# --- фильтры состояний ---


@pytest.mark.anyio
async def test_text_in_confirming_does_not_start_new_draft(
    dp, bot, session_fake, draft_and_save
) -> None:
    """В confirming текст не считается новым заданием — ждём кнопку."""
    draft_calls, save_calls = draft_and_save

    await feed_message(dp, bot, "матан №5", 2050)
    sent_before = len(session_fake.sent)

    await feed_message(dp, bot, "ещё одно задание", 2050, update_id=3)

    assert draft_calls == [(2050, "матан №5", [])]
    assert save_calls == []
    assert len(session_fake.sent) == sent_before
    assert await _state(dp, bot, 2050) == HomeworkStates.confirming


@pytest.mark.anyio
async def test_waiting_for_code_does_not_draft_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Ввод инвайт-кода в FSM не должен уходить как задание."""
    draft_calls: list = []
    joined: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append(args)
        return DRAFT

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined.append((user_id, invite_code))
        return {
            "invite_code": "ABC1234",
            "posting_policy": "owner_only",
            "is_owner": False,
            "can_post": False,
        }

    async def fake_get(*args, **kwargs):
        return None

    _patch(
        monkeypatch,
        draft_homework=fake_draft,
        join_group=fake_join,
        get_my_group=fake_get,
    )

    await feed_callback(dp, bot, "onboarding:join", 2051)
    await feed_message(dp, bot, "abc1234", 2051, update_id=3)

    assert draft_calls == []
    assert joined == [(2051, "ABC1234")]


@pytest.mark.anyio
async def test_unknown_command_does_not_draft_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    draft_calls: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append(args)
        return DRAFT

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "/unknown", 2052)

    assert draft_calls == []
    assert session_fake.sent == []


@pytest.mark.anyio
async def test_group_chat_text_is_ignored(dp, bot, session_fake, monkeypatch) -> None:
    draft_calls: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append(args)
        return DRAFT

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, "матан №5", 2053, chat_type="group")

    assert draft_calls == []
    assert session_fake.sent == []


@pytest.mark.anyio
async def test_photo_without_caption_asks_for_caption(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Фото без подписи не разбирается: разбирать нечего."""
    draft_calls: list = []

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append(args)
        return DRAFT

    _patch(monkeypatch, draft_homework=fake_draft)

    await feed_message(dp, bot, None, 2054, photo=photo_sizes())

    assert draft_calls == []
    assert "Добавьте к файлу подпись" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 2054) is None


@pytest.mark.anyio
async def test_sticker_gets_unsupported_content_reply(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Не фото и не документ — понятный отказ вместо молчания."""
    _patch(monkeypatch, draft_homework=lambda *a, **k: None)

    sticker = {
        "file_id": "sticker-id",
        "file_unique_id": "u-sticker",
        "type": "regular",
        "width": 512,
        "height": 512,
        "is_animated": False,
        "is_video": False,
    }
    await feed_message(dp, bot, None, 2055, sticker=sticker)

    assert session_fake.sent[-1]["text"] == "Принимаю только текст, фото и документы."


# --- вложения (Шаг 12.2) ---


PHOTO_ATTACHMENT = {"telegram_file_id": "photo-file-id", "file_type": "photo"}
DOCUMENT_ATTACHMENT = {"telegram_file_id": "document-file-id", "file_type": "document"}


@pytest.mark.anyio
async def test_photo_with_caption_creates_draft_with_attachment(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Подпись к фото играет роль текста задания, файл сразу идёт в черновик."""
    draft_calls, save_calls = draft_and_save
    user_id = 2060

    await feed_message(
        dp, bot, None, user_id, photo=photo_sizes(), caption="матан №5"
    )

    assert draft_calls == [(user_id, "матан №5", [])]
    last = session_fake.sent[-1]
    assert "Вложения: 1 шт." in last["text"]
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=3, message_id=last["message_id"]
    )

    # Файл уходит на бэкенд только при подтверждении.
    assert save_calls[0][6] == [PHOTO_ATTACHMENT]


@pytest.mark.anyio
async def test_document_with_caption_is_attached_as_document(
    dp, bot, session_fake, draft_and_save
) -> None:
    draft_calls, _save_calls = draft_and_save
    user_id = 2061

    await feed_message(
        dp,
        bot,
        None,
        user_id,
        document=document_object(file_name="параграф.pdf"),
        caption="физика параграф 3",
    )

    assert draft_calls == [(user_id, "физика параграф 3", [])]
    assert "Вложения: 1 шт." in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_attachment_survives_clarification_round(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Повторный разбор не затирает приложенный файл."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2062

    await feed_message(
        dp, bot, None, user_id, photo=photo_sizes(), caption="стр 5"
    )
    await feed_callback(
        dp, bot, "hw:clarify", user_id, update_id=3, message_id=_draft_message_id(session_fake)
    )
    await feed_message(dp, bot, "это математика", user_id, update_id=4)

    # Новый предпросмотр по-прежнему знает про файл.
    assert "Вложения: 1 шт." in session_fake.sent[-1]["text"]

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=5, message_id=_draft_message_id(session_fake)
    )

    assert save_calls[0][6] == [PHOTO_ATTACHMENT]


@pytest.mark.anyio
async def test_media_in_confirming_is_added_to_draft(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Файл вдогонку к черновику добавляется и перерисовывает предпросмотр."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2063

    await feed_message(dp, bot, "матан №5", user_id)
    preview_id = _draft_message_id(session_fake)

    await feed_message(dp, bot, None, user_id, update_id=3, photo=photo_sizes())

    edit = session_fake.edits[-1]
    assert "Вложения: 1 шт." in edit["text"]
    # Клавиатура подтверждения остаётся на месте.
    assert _buttons(edit["reply_markup"]) == [
        "homework.add.preview.scope",
        "homework.add.preview.confirm",
        "homework.add.preview.cancel",
        "homework.add.preview.clarify",
    ]

    await feed_message(
        dp, bot, None, user_id, update_id=4, document=document_object()
    )
    assert "Вложения: 2 шт." in session_fake.edits[-1]["text"]
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=5, message_id=preview_id
    )

    assert save_calls[0][6] == [PHOTO_ATTACHMENT, DOCUMENT_ATTACHMENT]


@pytest.mark.anyio
async def test_sixth_attachment_is_rejected_and_draft_kept(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Больше пяти файлов — отказ, но черновик и состояние целы."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2064

    await feed_message(dp, bot, "матан №5", user_id)
    preview_id = _draft_message_id(session_fake)

    for index in range(MAX_ATTACHMENTS):
        await feed_message(
            dp,
            bot,
            None,
            user_id,
            update_id=10 + index,
            photo=photo_sizes(file_id=f"photo-{index}"),
        )

    edits_before_reject = len(session_fake.edits)
    await feed_message(
        dp, bot, None, user_id, update_id=30, photo=photo_sizes(file_id="photo-last")
    )

    assert session_fake.sent[-1]["text"] == ATTACHMENTS_LIMIT_TEXT
    assert len(session_fake.edits) == edits_before_reject
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=31, message_id=preview_id
    )

    assert len(save_calls[0][6]) == MAX_ATTACHMENTS
    assert save_calls[0][6][-1] == {
        "telegram_file_id": f"photo-{MAX_ATTACHMENTS - 1}",
        "file_type": "photo",
    }


@pytest.mark.anyio
async def test_too_large_photo_with_caption_is_rejected(
    dp, bot, session_fake, draft_and_save
) -> None:
    draft_calls, _save_calls = draft_and_save
    user_id = 2065

    await feed_message(
        dp,
        bot,
        None,
        user_id,
        photo=photo_sizes(file_size=MAX_ATTACHMENT_SIZE + 1),
        caption="матан №5",
    )

    assert session_fake.sent[-1]["text"] == ATTACHMENT_TOO_LARGE_TEXT
    assert draft_calls == []
    assert await _state(dp, bot, user_id) is None


@pytest.mark.anyio
async def test_too_large_document_in_confirming_keeps_draft(
    dp, bot, session_fake, draft_and_save
) -> None:
    _draft_calls, save_calls = draft_and_save
    user_id = 2066

    await feed_message(dp, bot, "матан №5", user_id)
    preview_id = _draft_message_id(session_fake)
    edits_before = len(session_fake.edits)

    await feed_message(
        dp,
        bot,
        None,
        user_id,
        update_id=3,
        document=document_object(file_size=MAX_ATTACHMENT_SIZE + 1),
    )

    assert session_fake.sent[-1]["text"] == ATTACHMENT_TOO_LARGE_TEXT
    assert len(session_fake.edits) == edits_before
    assert await _state(dp, bot, user_id) == HomeworkStates.confirming

    # Черновик по-прежнему можно подтвердить — без отклонённого файла.
    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=4, message_id=preview_id
    )
    assert save_calls[0][6] == []


@pytest.mark.anyio
async def test_files_button_sends_attachments(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка «📎 Файлы» отправляет фото и документ по их file_id."""
    calls: list[tuple] = []

    async def fake_get(user_id: int, homework_id: int):
        calls.append((user_id, homework_id))
        return {
            "id": homework_id,
            "attachments": [
                {"id": 1, "telegram_file_id": "AgAC-photo", "file_type": "photo"},
                {"id": 2, "telegram_file_id": "BQAC-doc", "file_type": "document"},
            ],
        }

    _patch(monkeypatch, get_homework=fake_get)

    await feed_callback(dp, bot, "files:7", 2067)

    assert calls == [(2067, 7)]
    media = [
        entry
        for entry in session_fake.sent
        if entry["method"] in ("SendPhoto", "SendDocument")
    ]
    assert [(entry["method"], entry["file_id"]) for entry in media] == [
        ("SendPhoto", "AgAC-photo"),
        ("SendDocument", "BQAC-doc"),
    ]
    # «Часики» снимаются без текста.
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_files_button_without_attachments_shows_empty_screen(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return {"id": 7, "attachments": []}

    _patch(monkeypatch, get_homework=fake_get)

    await feed_callback(dp, bot, "files:7", 2068)

    # Вложения — это отдельный экран с пустым состоянием, а не alert.
    assert "Вложений нет" in session_fake.sent[-1]["text"]
    assert [
        entry
        for entry in session_fake.sent
        if entry["method"] in ("SendPhoto", "SendDocument")
    ] == []


@pytest.mark.anyio
async def test_files_button_for_missing_item_shows_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_homework=fake_get)

    await feed_callback(dp, bot, "files:7", 2068)

    assert session_fake.answered[-1]["text"] == EDIT_STALE_TEXT
    assert session_fake.answered[-1]["show_alert"] is True


@pytest.mark.anyio
async def test_files_button_backend_error_shows_generic_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        raise ApiError(500, "backend is down")

    _patch(monkeypatch, get_homework=fake_get)

    await feed_callback(dp, bot, "files:7", 2069)

    assert "Сервис временно недоступен" in session_fake.answered[-1]["text"]
    assert session_fake.answered[-1]["show_alert"] is True


# --- вложения из Mini App (Шаг 16) ---


@pytest.mark.anyio
async def test_confirm_sends_file_base64_when_download_succeeds(
    dp, bot, session_fake, draft_and_save, monkeypatch
) -> None:
    """Байты, скачанные из Telegram, уходят на бэкенд вместе с file_id."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2070
    payload = b"\x89PNG\r\n\x1a\nfake"

    async def fake_download(_bot, file_id: str) -> bytes:
        assert file_id == "photo-file-id"
        return payload

    monkeypatch.setattr(
        "bot.handlers.homework._download_attachment_bytes", fake_download
    )

    await feed_message(
        dp, bot, None, user_id, photo=photo_sizes(), caption="матан №5"
    )
    preview_id = _draft_message_id(session_fake)

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=3, message_id=preview_id
    )

    attachment = save_calls[0][6][0]
    assert attachment["telegram_file_id"] == "photo-file-id"
    assert attachment["file_type"] == "photo"
    assert base64.b64decode(attachment["file_base64"]) == payload
    assert attachment["mime_type"] == "image/jpeg"


@pytest.mark.anyio
async def test_confirm_falls_back_to_file_id_when_download_fails(
    dp, bot, session_fake, draft_and_save, monkeypatch
) -> None:
    """Сбой скачивания не роняет сохранение: остаётся только file_id."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2071

    async def fake_download(_bot, _file_id: str) -> bytes:
        raise RuntimeError("network is down")

    monkeypatch.setattr(
        "bot.handlers.homework._download_attachment_bytes", fake_download
    )

    await feed_message(
        dp, bot, None, user_id, photo=photo_sizes(), caption="матан №5"
    )
    preview_id = _draft_message_id(session_fake)

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=3, message_id=preview_id
    )

    assert save_calls[0][6] == [PHOTO_ATTACHMENT]
    # Задание всё равно сохранено: открыта карточка.
    assert "📋 Задание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_confirm_does_not_download_unsupported_document_type(
    dp, bot, session_fake, draft_and_save, monkeypatch
) -> None:
    """Формат вне белого списка не скачиваем: остаётся file_id, задание цело."""
    _draft_calls, save_calls = draft_and_save
    user_id = 2072
    downloads: list[str] = []

    async def fake_download(_bot, file_id: str) -> bytes:
        downloads.append(file_id)
        return b"data"

    monkeypatch.setattr(
        "bot.handlers.homework._download_attachment_bytes", fake_download
    )

    archive = document_object(file_name="archive.rar")
    archive["mime_type"] = "application/x-rar-compressed"

    await feed_message(
        dp, bot, None, user_id, document=archive, caption="матан №5"
    )
    preview_id = _draft_message_id(session_fake)

    await feed_callback(
        dp, bot, "hw:confirm", user_id, update_id=3, message_id=preview_id
    )

    assert downloads == []
    assert save_calls[0][6] == [
        {"telegram_file_id": "document-file-id", "file_type": "document"}
    ]


@pytest.mark.anyio
async def test_files_button_downloads_server_stored_attachments(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Вложение без file_id скачивается с бэкенда и уходит BufferedInputFile."""
    calls: list[tuple[int, int]] = []

    async def fake_get(_user_id: int, homework_id: int):
        return {
            "id": homework_id,
            "attachments": [
                {
                    "id": 11,
                    "telegram_file_id": None,
                    "file_type": "photo",
                    "mime_type": "image/png",
                    "download_url": "/attachments/11",
                },
                {
                    "id": 12,
                    "telegram_file_id": None,
                    "file_type": "document",
                    "mime_type": "application/pdf",
                    "download_url": "/attachments/12",
                },
            ],
        }

    async def fake_download(user_id: int, attachment_id: int):
        calls.append((user_id, attachment_id))
        if attachment_id == 11:
            return b"png-bytes", "image/png"
        return b"%PDF-1.4", "application/pdf"

    _patch(
        monkeypatch,
        get_homework=fake_get,
        download_attachment=fake_download,
    )

    await feed_callback(dp, bot, "files:7", 2072)

    assert calls == [(2072, 11), (2072, 12)]
    media = [
        entry
        for entry in session_fake.sent
        if entry["method"] in ("SendPhoto", "SendDocument")
    ]
    assert [entry["method"] for entry in media] == ["SendPhoto", "SendDocument"]
    assert media[0]["file_id"].data == b"png-bytes"
    assert media[0]["file_id"].filename == "attachment-11.png"
    assert media[1]["file_id"].data == b"%PDF-1.4"
    assert media[1]["file_id"].filename == "attachment-12.pdf"


# --- список ---


@pytest.mark.anyio
async def test_list_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        return None

    _patch(monkeypatch, list_homework=fake_list)

    await feed_message(dp, bot, "/list", 2100)

    assert "Вы не в группе. Создайте её или присоединитесь по коду." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None


@pytest.mark.anyio
async def test_list_with_items_sends_html(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch(monkeypatch, list_homework=fake_list)

    await feed_message(dp, bot, "/list", 2101)

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert "<b>Математика</b>" in last["text"]
    assert last["reply_markup"] is not None


@pytest.mark.anyio
async def test_list_requests_actual_only_and_shows_archive_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_list(user_id, include_archived=False, sort_by=None):
        calls.append((user_id, include_archived, sort_by))
        return HOMEWORK_ITEMS

    _patch(monkeypatch, list_homework=fake_list)

    await feed_message(dp, bot, "/list", 2108)

    # Шаг 19: по умолчанию — срочность; архив остаётся нижней кнопкой.
    assert calls == [(2108, False, "deadline")]
    buttons = _buttons(session_fake.sent[-1]["reply_markup"])
    assert buttons[-1] == "list:archive:1:deadline"
    assert "list:sort:subject:0" in buttons


@pytest.mark.anyio
async def test_archive_toggle_loads_archive_and_switches_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_list(user_id, include_archived=False, sort_by=None):
        calls.append((user_id, include_archived, sort_by))
        return HOMEWORK_ITEMS

    _patch(monkeypatch, list_homework=fake_list)

    # Callback несёт текущую сортировку: архив не сбрасывает вид списка.
    await feed_callback(dp, bot, "list:archive:1:deadline", 2109)

    assert calls == [(2109, True, "deadline")]
    assert session_fake.answered[-1]["text"] is None
    edit = session_fake.edits[-1]
    assert edit["parse_mode"] == "HTML"
    assert "<b>Математика</b>" in edit["text"]
    assert _buttons(edit["reply_markup"])[-1] == "list:archive:0:deadline"


@pytest.mark.anyio
async def test_sort_toggle_switches_to_subjects_and_back(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_list(user_id, include_archived=False, sort_by=None):
        calls.append((user_id, include_archived, sort_by))
        return HOMEWORK_ITEMS

    _patch(monkeypatch, list_homework=fake_list)

    await feed_callback(dp, bot, "list:sort:subject:0", 2114)

    assert calls == [(2114, False, "subject")]
    edit = session_fake.edits[-1]
    # Группировка по предметам: заголовок предмета отдельной строкой.
    assert edit["text"].splitlines()[0] == "<b>Математика</b>"
    assert "list:sort:deadline:0" in _buttons(edit["reply_markup"])

    await feed_callback(dp, bot, "list:sort:deadline:0", 2114, update_id=6)
    assert calls[-1] == (2114, False, "deadline")
    assert "list:sort:subject:0" in _buttons(session_fake.edits[-1]["reply_markup"])


@pytest.mark.anyio
async def test_archive_toggle_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        return None

    _patch(monkeypatch, list_homework=fake_list)

    await feed_callback(dp, bot, "list:archive:1", 2110)

    assert "Вы не в группе. Создайте её или присоединитесь по коду." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None
    assert session_fake.edits == []


# --- поиск по заданиям ---


SEARCH_ITEMS = [
    {
        "id": 11,
        "subject": "История",
        "description": "Параграф 12 упр 4",
        "deadline": None,
        "completed_by": [],
    }
]


@pytest.mark.anyio
async def test_search_with_argument_searches_immediately(
    dp, bot, session_fake, monkeypatch
) -> None:
    search_calls: list[tuple] = []

    async def fake_search(user_id: int, query: str):
        search_calls.append((user_id, query))
        return SEARCH_ITEMS

    _patch(monkeypatch, search_homework=fake_search)

    await feed_message(dp, bot, "/search параграф 12", 2111)

    assert search_calls == [(2111, "параграф 12")]
    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert "🔍 <b>Найдено по запросу «параграф 12»:</b>" in last["text"]
    assert "Параграф 12 упр 4" in last["text"]
    # Команда с аргументом не включает FSM: запрос уже есть.
    assert await _state(dp, bot, 2111) is None


@pytest.mark.anyio
async def test_search_without_argument_asks_query_and_next_text_searches(
    dp, bot, session_fake, monkeypatch, draft_and_save
) -> None:
    draft_calls, save_calls = draft_and_save
    search_calls: list[tuple] = []

    async def fake_group(user_id: int) -> dict:
        return {"id": 1, "invite_code": "ABC1234", "is_owner": True}

    async def fake_search(user_id: int, query: str):
        search_calls.append((user_id, query))
        return SEARCH_ITEMS

    _patch(monkeypatch, get_my_group=fake_group, search_homework=fake_search)

    await feed_message(dp, bot, "/search", 2112)

    assert (
        session_fake.sent[-1]["text"]
        == SEARCH_PROMPT_TEXT
    )
    assert _buttons(session_fake.sent[-1]["reply_markup"]) == ["search:cancel"]
    assert await _state(dp, bot, 2112) == SearchStates.waiting_for_query

    await feed_message(dp, bot, "параграф", 2112, update_id=3)

    assert search_calls == [(2112, "параграф")]
    # Текст в ожидании запроса — это поиск, а не новое домашнее задание.
    assert draft_calls == []
    assert save_calls == []
    assert await _state(dp, bot, 2112) is None
    assert "Найдено по запросу «параграф»" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_search_without_argument_and_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_group(user_id: int):
        return None

    search_calls: list = []

    async def fake_search(*args, **kwargs):
        search_calls.append(args)
        return []

    _patch(monkeypatch, get_my_group=fake_group, search_homework=fake_search)

    await feed_message(dp, bot, "/search", 2113)

    assert "Вы не в группе. Создайте её или присоединитесь по коду." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None
    assert search_calls == []
    assert await _state(dp, bot, 2113) is None


@pytest.mark.anyio
async def test_search_without_group_by_argument_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_search(*args, **kwargs):
        return None

    _patch(monkeypatch, search_homework=fake_search)

    await feed_message(dp, bot, "/search параграф", 2114)

    assert "Вы не в группе. Создайте её или присоединитесь по коду." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None


@pytest.mark.anyio
async def test_search_nothing_found_message(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_search(*args, **kwargs):
        return []

    _patch(monkeypatch, search_homework=fake_search)

    await feed_message(dp, bot, "/search зебра", 2115)

    assert session_fake.sent[-1]["text"] == SEARCH_EMPTY_RESULTS_TEXT
    callbacks = _buttons(session_fake.sent[-1]["reply_markup"])
    assert callbacks == ["search:new", "search:back"]


@pytest.mark.anyio
async def test_search_empty_query_400_asks_for_text(
    dp, bot, session_fake, monkeypatch
) -> None:
    """400 от бэкенда — просьба ввести текст, а не «сервис недоступен»."""

    async def fake_search(*args, **kwargs):
        raise ApiError(400, "Search query is empty")

    _patch(monkeypatch, search_homework=fake_search)

    await feed_message(dp, bot, "/search 7", 2116)

    assert session_fake.sent[-1]["text"] == SEARCH_EMPTY_QUERY_TEXT


@pytest.mark.anyio
async def test_search_cancel_clears_state_and_edits_message(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_group(user_id: int) -> dict:
        return {"id": 1, "invite_code": "ABC1234", "is_owner": True}

    _patch(monkeypatch, get_my_group=fake_group)

    await feed_message(dp, bot, "/search", 2117)
    assert await _state(dp, bot, 2117) == SearchStates.waiting_for_query

    await feed_callback(dp, bot, "search:cancel", 2117, update_id=3)

    assert session_fake.sent[-1]["text"] == MENU_HINT_TEXT
    # «Отмена» возвращает в главное меню, а не оставляет пустое сообщение.
    assert session_fake.sent[-1]["reply_markup"] is not None
    assert await _state(dp, bot, 2117) is None


# --- отметки выполнения ---


@pytest.mark.anyio
async def test_toggle_edits_message_and_answers(
    dp, bot, session_fake, monkeypatch
) -> None:
    toggled: list[tuple] = []

    async def fake_toggle(homework_id: int, user_id: int) -> dict:
        toggled.append((homework_id, user_id))
        return {"completed": True}

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    await feed_callback(dp, bot, "toggle:7", 2102)

    assert toggled == [(7, 2102)]
    assert session_fake.answered[-1]["text"] == "Отмечено ✅"
    assert session_fake.edits[-1]["parse_mode"] == "HTML"
    assert "<b>Математика</b>" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_toggle_unchecked_answers_mark_removed(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_toggle(*args, **kwargs) -> dict:
        return {"completed": False}

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    await feed_callback(dp, bot, "toggle:7", 2103)

    assert session_fake.answered[-1]["text"] == "Отметка снята"


@pytest.mark.anyio
async def test_toggle_not_found_shows_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_toggle(*args, **kwargs) -> dict:
        raise ApiError(404, "Homework item not found")

    _patch(monkeypatch, toggle_completion=fake_toggle)

    await feed_callback(dp, bot, "toggle:999", 2104)

    assert session_fake.answered[-1]["text"] == "Задание не найдено"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_toggle_ignores_message_not_modified(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Повторное нажатие даёт «message is not modified» — это не ошибка."""

    async def fake_toggle(*args, **kwargs) -> dict:
        return {"completed": True}

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    session_fake.edit_error = "Bad Request: message is not modified"
    await feed_callback(dp, bot, "toggle:7", 2105)

    assert session_fake.answered[-1]["text"] == "Отмечено ✅"


@pytest.mark.anyio
async def test_toggle_unexpected_bad_request_goes_to_global_handler(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Неожиданный TelegramBadRequest ловит глобальный обработчик (errors.py).

    Сам хендлер отметки его не глотает (глотается только «message is not
    modified»), поэтому проверяем, что до пользователя доходит общий текст
    ошибки, а наружу ничего не летит.
    """

    async def fake_toggle(*args, **kwargs) -> dict:
        return {"completed": True}

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    session_fake.edit_error = "Bad Request: chat not found"
    await feed_callback(dp, bot, "toggle:7", 2107)

    # Сначала — обычный ответ колбэка, затем сообщение от обработчика ошибок.
    assert session_fake.answered[0]["text"] == "Отмечено ✅"
    assert session_fake.answered[-1]["text"] == GENERIC_ERROR_TEXT
    assert session_fake.answered[-1]["show_alert"] is True


# --- нижнее меню (Шаг 19) ---

MENU_GROUP = {
    "id": 1,
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
    "schedule_mode": "weekly",
    "current_week_parity": None,
    "has_group_schedule": True,
    "has_personal_schedule": False,
}

MENU_MEMBERS = [
    {
        "telegram_user_id": 2201,
        "full_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 2202,
        "full_name": "Пётр",
        "is_owner": False,
        "can_post": False,
    },
]

MENU_SCHEDULE = [
    {"id": 3, "weekday": 0, "subject": "Математика", "week_type": "every"}
]


def _patch_menu(monkeypatch, list_homework_func) -> list[tuple]:
    search_calls: list[tuple] = []

    async def fake_group(*args, **kwargs):
        return MENU_GROUP

    async def fake_members(*args, **kwargs):
        return MENU_MEMBERS

    async def fake_schedule(*args, **kwargs):
        return MENU_SCHEDULE

    async def fake_search(user_id: int, query: str):
        search_calls.append((user_id, query))
        return SEARCH_ITEMS

    _patch(
        monkeypatch,
        get_my_group=fake_group,
        list_members=fake_members,
        list_schedule=fake_schedule,
        list_homework=list_homework_func,
        search_homework=fake_search,
    )
    return search_calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    "button, expected",
    [
        (BTN_HOMEWORK, "<b>Математика</b>"),
        (BTN_SCHEDULE, "📅"),
        (BTN_GROUP, "Участников: 2"),
    ],
)
async def test_menu_buttons_reset_fsm_and_open_section(
    dp, bot, session_fake, monkeypatch, draft_and_save, button, expected
) -> None:
    """Кнопка меню из активного FSM: состояние сброшено, экран открыт."""
    draft_calls, save_calls = draft_and_save

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch_menu(monkeypatch, fake_list)

    await feed_message(dp, bot, "матан №5", 2200)
    assert await _state(dp, bot, 2200) == HomeworkStates.confirming

    await feed_message(dp, bot, button, 2200, update_id=5)

    # Текст кнопки не стал новым заданием, FSM очищен.
    assert draft_calls == [(2200, "матан №5", [])]
    assert save_calls == []
    assert await _state(dp, bot, 2200) is None
    assert expected in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_menu_search_button_waits_for_query_and_searches(
    dp, bot, session_fake, monkeypatch, draft_and_save
) -> None:
    draft_calls, _save_calls = draft_and_save

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    search_calls = _patch_menu(monkeypatch, fake_list)

    await feed_message(dp, bot, "матан №5", 2201)
    assert await _state(dp, bot, 2201) == HomeworkStates.confirming

    await feed_message(dp, bot, BTN_SEARCH, 2201, update_id=5)

    assert await _state(dp, bot, 2201) == SearchStates.waiting_for_query
    assert "Введите слово или фразу для поиска" in session_fake.sent[-1]["text"]
    assert draft_calls == [(2201, "матан №5", [])]

    await feed_message(dp, bot, "параграф", 2201, update_id=6)

    assert search_calls == [(2201, "параграф")]
    assert await _state(dp, bot, 2201) is None
    assert "Найдено по запросу «параграф»" in session_fake.sent[-1]["text"]
    # Поиск не превратился в новое задание.
    assert draft_calls == [(2201, "матан №5", [])]


# --- нижнее меню (Шаг 19) ---

MENU_GROUP = {
    "id": 1,
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
    "schedule_mode": "weekly",
    "current_week_parity": None,
    "has_group_schedule": True,
    "has_personal_schedule": False,
}

MENU_MEMBERS = [
    {
        "telegram_user_id": 2201,
        "full_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 2202,
        "full_name": "Пётр",
        "is_owner": False,
        "can_post": False,
    },
]

MENU_SCHEDULE = [
    {"id": 3, "weekday": 0, "subject": "Математика", "week_type": "every"}
]


def _patch_menu(monkeypatch, list_homework) -> list[tuple]:
    search_calls: list[tuple] = []

    async def fake_group(*args, **kwargs):
        return MENU_GROUP

    async def fake_members(*args, **kwargs):
        return MENU_MEMBERS

    async def fake_schedule(*args, **kwargs):
        return MENU_SCHEDULE

    async def fake_search(user_id: int, query: str):
        search_calls.append((user_id, query))
        return SEARCH_ITEMS

    _patch(
        monkeypatch,
        get_my_group=fake_group,
        list_members=fake_members,
        list_schedule=fake_schedule,
        list_homework=list_homework,
        search_homework=fake_search,
    )
    return search_calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    "button, expected",
    [
        (BTN_HOMEWORK, "<b>Математика</b>"),
        (BTN_SCHEDULE, "📅"),
        (BTN_GROUP, "Участников: 2"),
    ],
)
async def test_menu_buttons_reset_fsm_and_open_section(
    dp, bot, session_fake, monkeypatch, draft_and_save, button, expected
) -> None:
    """Кнопка меню из активного FSM: состояние сброшено, экран открыт."""
    draft_calls, save_calls = draft_and_save

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    _patch_menu(monkeypatch, fake_list)

    await feed_message(dp, bot, "матан №5", 2200)
    assert await _state(dp, bot, 2200) == HomeworkStates.confirming

    await feed_message(dp, bot, button, 2200, update_id=5)

    # Текст кнопки не стал новым заданием, FSM очищен.
    assert draft_calls == [(2200, "матан №5", [])]
    assert save_calls == []
    assert await _state(dp, bot, 2200) is None
    assert expected in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_menu_search_button_waits_for_query_and_searches(
    dp, bot, session_fake, monkeypatch, draft_and_save
) -> None:
    draft_calls, _save_calls = draft_and_save

    async def fake_list(*args, **kwargs):
        return HOMEWORK_ITEMS

    search_calls = _patch_menu(monkeypatch, fake_list)

    await feed_message(dp, bot, "матан №5", 2201)
    assert await _state(dp, bot, 2201) == HomeworkStates.confirming

    await feed_message(dp, bot, BTN_SEARCH, 2201, update_id=5)

    assert await _state(dp, bot, 2201) == SearchStates.waiting_for_query
    assert "Введите слово или фразу для поиска" in session_fake.sent[-1]["text"]
    assert draft_calls == [(2201, "матан №5", [])]

    await feed_message(dp, bot, "параграф", 2201, update_id=6)

    assert search_calls == [(2201, "параграф")]
    assert await _state(dp, bot, 2201) is None
    assert "Найдено по запросу «параграф»" in session_fake.sent[-1]["text"]
    # Поиск не превратился в новое задание.
    assert draft_calls == [(2201, "матан №5", [])]


# --- Шаг 23.2: личные ДЗ, правка, удаление, вложения ---

EDITABLE_ITEM = {
    "id": 7,
    "subject": "Математика",
    "description": "№5, стр. 12",
    "deadline": "2026-12-15",
    "deadline_from_schedule": False,
    "completed_by": [],
    "is_personal": False,
    "can_edit": True,
    "attachments": [],
}


def _editable(**overrides) -> dict:
    return {**EDITABLE_ITEM, **overrides}


def _button_texts(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


@pytest.fixture
def editable_api(monkeypatch):
    """Моки правки/удаления/вложений + журналы вызовов."""
    calls = {
        "get": [],
        "update": [],
        "draft_edit": [],
        "delete": [],
        "delete_attachment": [],
        "add_attachment": [],
        "list": [],
    }
    item = _editable()

    async def fake_get(user_id, homework_id):
        calls["get"].append((user_id, homework_id))
        return item

    async def fake_update(user_id, homework_id, fields):
        calls["update"].append((user_id, homework_id, fields))
        return {**item, **{k: v for k, v in fields.items() if v is not None}}

    async def fake_draft_edit(user_id, homework_id, raw_text, clarifications=None):
        calls["draft_edit"].append(
            (user_id, homework_id, raw_text, list(clarifications or []))
        )
        return {
            "homework_id": homework_id,
            "fields": [
                {
                    "field": "description",
                    "before": item.get("description"),
                    "after": raw_text,
                }
            ],
            "has_changes": True,
            "needs_clarification": False,
            "clarification_question": None,
        }

    async def fake_delete(user_id, homework_id):
        calls["delete"].append((user_id, homework_id))
        return True

    async def fake_delete_attachment(user_id, attachment_id):
        calls["delete_attachment"].append((user_id, attachment_id))
        return True

    async def fake_add_attachment(user_id, homework_id, attachment):
        calls["add_attachment"].append((user_id, homework_id, attachment))
        return {"id": 99, "file_type": "photo"}

    async def fake_list(user_id, include_archived=False, sort_by=None, scope=None):
        calls["list"].append((user_id, include_archived, sort_by, scope))
        return [item]

    _patch(
        monkeypatch,
        get_homework=fake_get,
        update_homework=fake_update,
        draft_homework_edit=fake_draft_edit,
        delete_homework=fake_delete,
        delete_attachment=fake_delete_attachment,
        add_attachment=fake_add_attachment,
        list_homework=fake_list,
    )
    return calls


def _no_right_group(monkeypatch) -> None:
    """Участник без права публикации."""

    async def fake_group(user_id: int) -> dict:
        return {
            "id": 1,
            "invite_code": "ABCDEFG",
            "posting_policy": "owner_only",
            "is_owner": False,
            "can_post": False,
        }

    _patch(monkeypatch, get_my_group=fake_group)


@pytest.mark.anyio
async def test_participant_without_right_gets_personal_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Нет права публикации — не 403, а автоматический личный черновик."""
    _no_right_group(monkeypatch)
    draft_scopes: list[str] = []
    save_scopes: list[str] = []

    async def fake_draft(user_id, raw_text, clarifications=None, scope="group"):
        draft_scopes.append(scope)
        return DRAFT

    async def fake_save(*args, **kwargs):
        save_scopes.append(kwargs.get("scope"))
        return SAVED

    _patch(monkeypatch, draft_homework=fake_draft, save_homework=fake_save)

    await feed_message(dp, bot, "матан №5", 2101)

    assert draft_scopes == ["personal"]
    preview = session_fake.sent[-1]
    assert "👤 Личное задание (видно только вам)" in preview["text"]
    # Переключать нечего: кнопки области нет.
    assert "homework.add.preview.scope" not in _buttons(preview["reply_markup"])

    await feed_callback(
        dp, bot, "hw:confirm", 2101, message_id=preview["message_id"]
    )

    assert save_scopes == ["personal"]


@pytest.mark.anyio
async def test_scope_toggle_switches_group_and_personal(
    dp, bot, session_fake, draft_and_save
) -> None:
    """Участник с правом публикации переключает область одним тапом."""
    await feed_message(dp, bot, "матан №5", 2102)
    preview = session_fake.sent[-1]
    assert "👥 Для группы" in preview["text"]

    await feed_callback(
        dp,
        bot,
        "homework.add.preview.scope",
        2102,
        message_id=preview["message_id"],
        update_id=3,
    )
    assert "👤 Только для себя" in session_fake.edits[-1]["text"]
    assert "👥 Сделать групповым" in _button_texts(
        session_fake.edits[-1]["reply_markup"]
    )

    await feed_callback(
        dp,
        bot,
        "homework.add.preview.scope",
        2102,
        message_id=preview["message_id"],
        update_id=4,
    )
    assert "👥 Для группы" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_edit_menu_refuses_without_can_edit(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Подделанный callback без права правки — алерт, без изменений."""
    update_calls: list[tuple] = []

    async def fake_get(user_id, homework_id):
        return _editable(can_edit=False)

    async def fake_update(*args, **kwargs):
        update_calls.append((args, kwargs))
        return _editable()

    _patch(monkeypatch, get_homework=fake_get, update_homework=fake_update)

    await feed_callback(dp, bot, "hw_edit:7", 2103)

    assert update_calls == []
    assert session_fake.answered[-1]["text"] == EDIT_NOT_ALLOWED_TEXT
    assert session_fake.answered[-1]["show_alert"] is True


@pytest.mark.anyio
async def test_edit_start_prompt_renders(dp, bot, session_fake, editable_api) -> None:
    """`✏️ Изменить` открывает приглашение к свободной LLM-правке."""
    await feed_callback(dp, bot, "hw_edit:7", 2104)

    edit = session_fake.edits[-1]
    assert HOMEWORK_EDIT_PROMPT_TEXT in edit["text"]
    assert _buttons(edit["reply_markup"]) == [
        "homework.edit.manual:7",
        "homework.edit.preview.cancel:7",
    ]


@pytest.mark.anyio
async def test_edit_free_text_shows_preview_and_apply_patches(
    dp, bot, session_fake, editable_api
) -> None:
    """Карточка → текст → preview → «Применить» → карточка."""
    await feed_callback(dp, bot, "hw_edit:7", 2104, update_id=2)
    assert await _state(dp, bot, 2104) == HomeworkEditStates.waiting_for_text

    await feed_message(dp, bot, "№6, стр. 20", 2104, update_id=3)
    preview = session_fake.sent[-1]
    assert HOMEWORK_EDIT_PREVIEW_HEADER in preview["text"]
    assert "📝 Описание: №5, стр. 12 → №6, стр. 20" in preview["text"]
    assert editable_api["draft_edit"] == [(2104, 7, "№6, стр. 20", [])]
    assert await _state(dp, bot, 2104) == HomeworkEditStates.preview
    assert _buttons(preview["reply_markup"]) == [
        "homework.edit.preview.apply:7",
        "homework.edit.preview.clarify:7",
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]

    await feed_callback(
        dp,
        bot,
        "homework.edit.preview.apply:7",
        2104,
        message_id=preview["message_id"],
        update_id=4,
    )
    assert editable_api["update"] == [
        (2104, 7, {"description": "№6, стр. 20"})
    ]
    assert await _state(dp, bot, 2104) is None
    assert "📋 Задание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_edit_apply_sends_deadline_null_and_schedule_flag(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    """Снятие срока и режим «по расписанию» дают правильный PATCH."""
    drafts = [
        {
            "homework_id": 7,
            "fields": [
                {"field": "deadline", "before": "2026-12-15", "after": None}
            ],
            "has_changes": True,
            "needs_clarification": False,
            "clarification_question": None,
        },
        {
            "homework_id": 7,
            "fields": [
                {
                    "field": "deadline_from_schedule",
                    "before": False,
                    "after": True,
                }
            ],
            "has_changes": True,
            "needs_clarification": False,
            "clarification_question": None,
        },
    ]

    async def fake_draft_edit(*args, **kwargs):
        return drafts.pop(0)

    _patch(monkeypatch, draft_homework_edit=fake_draft_edit)

    for text in ("без срока", "по расписанию"):
        await feed_callback(dp, bot, "hw_edit:7", 2105, update_id=2)
        await feed_message(dp, bot, text, 2105, update_id=3)
        preview = session_fake.sent[-1]
        await feed_callback(
            dp,
            bot,
            "homework.edit.preview.apply:7",
            2105,
            message_id=preview["message_id"],
            update_id=4,
        )

    assert editable_api["update"] == [
        (2105, 7, {"deadline": None}),
        (2105, 7, {"deadline_from_schedule": True}),
    ]


@pytest.mark.anyio
async def test_edit_no_changes_has_only_back_and_cancel(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def fake_draft_edit(*args, **kwargs):
        return {
            "homework_id": 7,
            "fields": [],
            "has_changes": False,
            "needs_clarification": False,
            "clarification_question": None,
        }

    _patch(monkeypatch, draft_homework_edit=fake_draft_edit)

    await feed_callback(dp, bot, "hw_edit:7", 2106, update_id=2)
    await feed_message(dp, bot, "ничего не меняй", 2106, update_id=3)

    preview = session_fake.sent[-1]
    assert "Изменений нет." in preview["text"]
    assert _buttons(preview["reply_markup"]) == [
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]


@pytest.mark.anyio
async def test_edit_stale_preview_does_not_patch(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_edit:7", 2107, update_id=2)
    await feed_message(dp, bot, "новое описание", 2107, update_id=3)
    preview = session_fake.sent[-1]

    # Кнопка нажата на другом сообщении — это старый предпросмотр.
    await feed_callback(
        dp,
        bot,
        "homework.edit.preview.apply:7",
        2107,
        message_id=preview["message_id"] + 100,
        update_id=4,
    )

    assert editable_api["update"] == []
    assert await _state(dp, bot, 2107) is None
    assert session_fake.answered[-1]["text"] == HOMEWORK_EDIT_STALE_PREVIEW_TEXT


@pytest.mark.anyio
async def test_edit_clarification_round_resends_draft(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def fake_draft_edit(user_id, homework_id, raw_text, clarifications=None):
        if not clarifications:
            return {
                "homework_id": homework_id,
                "fields": [],
                "has_changes": False,
                "needs_clarification": True,
                "clarification_question": "На какую дату?",
            }
        return {
            "homework_id": homework_id,
            "fields": [
                {
                    "field": "deadline",
                    "before": "2026-12-15",
                    "after": "2026-12-20",
                }
            ],
            "has_changes": True,
            "needs_clarification": False,
            "clarification_question": None,
        }

    _patch(monkeypatch, draft_homework_edit=fake_draft_edit)

    await feed_callback(dp, bot, "hw_edit:7", 2108, update_id=2)
    await feed_message(dp, bot, "перенеси срок", 2108, update_id=3)
    clarification = session_fake.sent[-1]
    assert "На какую дату?" in clarification["text"]
    assert await _state(dp, bot, 2108) == HomeworkEditStates.waiting_for_clarification

    await feed_message(dp, bot, "на 20 декабря", 2108, update_id=4)
    preview = session_fake.sent[-1]
    assert "📅 Срок: 15.12 → 20.12" in preview["text"]
    assert await _state(dp, bot, 2108) == HomeworkEditStates.preview


@pytest.mark.anyio
async def test_edit_llm_503_falls_back_to_manual(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def failing_draft_edit(*args, **kwargs):
        raise ApiError(503, "unavailable")

    _patch(monkeypatch, draft_homework_edit=failing_draft_edit)

    await feed_callback(dp, bot, "hw_edit:7", 2109, update_id=2)
    await feed_message(dp, bot, "перенеси срок", 2109, update_id=3)

    fallback = session_fake.sent[-1]
    assert HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT in fallback["text"]
    assert await _state(dp, bot, 2109) == HomeworkEditStates.manual
    assert _buttons(fallback["reply_markup"]) == [
        "homework.edit.manual.subject:7",
        "homework.edit.manual.description:7",
        "homework.edit.manual.deadline:7",
        "homework.edit.manual.deadline.none:7",
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]


@pytest.mark.anyio
async def test_edit_manual_fallback_subject_patches_and_returns_to_card(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def failing_draft_edit(*args, **kwargs):
        raise ApiError(503, "unavailable")

    _patch(monkeypatch, draft_homework_edit=failing_draft_edit)

    await feed_callback(dp, bot, "hw_edit:7", 2113, update_id=2)
    await feed_message(dp, bot, "перенеси срок", 2113, update_id=3)

    await feed_callback(
        dp, bot, "homework.edit.manual.subject:7", 2113, update_id=4
    )
    assert await _state(dp, bot, 2113) == HomeworkEditStates.waiting_for_subject
    assert "новый предмет" in session_fake.sent[-1]["text"].casefold()

    await feed_message(dp, bot, "Физика", 2113, update_id=5)
    assert editable_api["update"] == [(2113, 7, {"subject": "Физика"})]
    assert "📋 Задание" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_edit_403_cancels_and_shows_error(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def forbidden(*args, **kwargs):
        raise ApiError(403, "forbidden")

    _patch(monkeypatch, draft_homework_edit=forbidden)

    await feed_callback(dp, bot, "hw_edit:7", 2110, update_id=2)
    await feed_message(dp, bot, "перенеси срок", 2110, update_id=3)

    assert await _state(dp, bot, 2110) is None
    assert any(
        "нет прав" in record["text"].casefold() for record in session_fake.sent
    )


@pytest.mark.anyio
async def test_edit_cancel_returns_to_card(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_edit:7", 2111, update_id=2)
    await feed_callback(
        dp, bot, "homework.edit.preview.cancel:7", 2111, update_id=3
    )

    assert await _state(dp, bot, 2111) is None
    assert "📋 Задание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_edit_back_returns_to_prompt(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_edit:7", 2112, update_id=2)
    await feed_message(dp, bot, "новое описание", 2112, update_id=3)
    preview = session_fake.sent[-1]

    await feed_callback(
        dp,
        bot,
        "homework.edit.preview.back:7",
        2112,
        message_id=preview["message_id"],
        update_id=4,
    )

    assert await _state(dp, bot, 2112) == HomeworkEditStates.waiting_for_text
    assert HOMEWORK_EDIT_PROMPT_TEXT in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_edit_subject_text_patches_item(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_subj:7", 2105, update_id=3)
    assert await _state(dp, bot, 2105) == HomeworkEditStates.waiting_for_subject

    await feed_message(dp, bot, "Физика", 2105, update_id=4)

    assert editable_api["update"] == [(2105, 7, {"subject": "Физика"})]
    assert await _state(dp, bot, 2105) is None
    assert "Предмет: Физика" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_edit_subject_dash_clears_subject(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_subj:7", 2106, update_id=3)
    await feed_message(dp, bot, "-", 2106, update_id=4)

    assert editable_api["update"] == [(2106, 7, {"subject": None})]


@pytest.mark.anyio
async def test_edit_description_text_patches_item(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_desc:7", 2107, update_id=3)
    await feed_message(dp, bot, "Новое описание", 2107, update_id=4)

    assert editable_api["update"] == [(2107, 7, {"description": "Новое описание"})]


@pytest.mark.anyio
async def test_edit_description_empty_keeps_state(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_desc:7", 2108, update_id=3)
    await feed_message(dp, bot, "   ", 2108, update_id=4)

    assert editable_api["update"] == []
    assert session_fake.sent[-1]["text"] == EDIT_DESCRIPTION_EMPTY_TEXT
    assert await _state(dp, bot, 2108) == HomeworkEditStates.waiting_for_description


@pytest.mark.anyio
async def test_edit_deadline_by_schedule_and_without(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_date_sched:7", 2109, update_id=3)
    await feed_callback(dp, bot, "hw_ed_date_none:7", 2109, update_id=4)

    assert editable_api["update"] == [
        (2109, 7, {"deadline_from_schedule": True}),
        (2109, 7, {"deadline": None, "deadline_from_schedule": False}),
    ]


@pytest.mark.anyio
async def test_edit_deadline_input_parses_date(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_date_input:7", 2110, update_id=3)
    assert await _state(dp, bot, 2110) == HomeworkEditStates.waiting_for_deadline

    await feed_message(dp, bot, "15.12.2026", 2110, update_id=4)

    assert editable_api["update"] == [
        (2110, 7, {"deadline": "2026-12-15", "deadline_from_schedule": False})
    ]


@pytest.mark.anyio
async def test_edit_deadline_invalid_keeps_state(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_date_input:7", 2111, update_id=3)
    await feed_message(dp, bot, "завтра", 2111, update_id=4)

    assert editable_api["update"] == []
    assert session_fake.sent[-1]["text"] == EDIT_DEADLINE_INVALID_TEXT
    assert await _state(dp, bot, 2111) == HomeworkEditStates.waiting_for_deadline


@pytest.mark.anyio
async def test_edit_attachment_delete_calls_api(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    item = _editable(
        attachments=[{"id": 3, "telegram_file_id": "AgAC", "file_type": "photo"}]
    )

    async def fake_get(user_id, homework_id):
        return item

    _patch(monkeypatch, get_homework=fake_get)

    await feed_callback(dp, bot, "hw_ed_att_del:7:3", 2112, update_id=3)

    assert editable_api["delete_attachment"] == [(2112, 3)]
    assert "Файлов: 1/5" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_edit_attachment_add_uploads_photo(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    async def fake_download(bot_instance, file_id):
        return b"jpeg-bytes"

    monkeypatch.setattr(
        "bot.handlers.homework._download_attachment_bytes", fake_download
    )

    await feed_callback(dp, bot, "hw_ed_att_add:7", 2113, update_id=3)
    assert await _state(dp, bot, 2113) == HomeworkEditStates.waiting_for_attachment

    await feed_message(
        dp, bot, None, 2113, update_id=4, photo=photo_sizes(file_size=1024)
    )

    assert len(editable_api["add_attachment"]) == 1
    user_id, homework_id, payload = editable_api["add_attachment"][0]
    assert (user_id, homework_id) == (2113, 7)
    assert payload["telegram_file_id"] == "photo-file-id"
    assert payload["file_type"] == "photo"
    assert payload["file_base64"] == base64.b64encode(b"jpeg-bytes").decode("ascii")


@pytest.mark.anyio
async def test_edit_attachment_add_rejects_large_file(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_att_add:7", 2114, update_id=3)
    await feed_message(
        dp,
        bot,
        None,
        2114,
        update_id=4,
        photo=photo_sizes(file_size=MAX_STORED_ATTACHMENT_SIZE + 1),
    )

    assert editable_api["add_attachment"] == []
    assert session_fake.sent[-1]["text"] == EDIT_ATTACHMENT_TOO_LARGE_TEXT


@pytest.mark.anyio
async def test_attachment_add_from_card_keeps_list_context(
    dp, bot, session_fake, editable_api, monkeypatch
) -> None:
    """Файл, добавленный из карточки, возвращает в карточку, а не в правку."""

    async def fake_download(bot_instance, file_id):
        return b"jpeg-bytes"

    monkeypatch.setattr(
        "bot.handlers.homework._download_attachment_bytes", fake_download
    )
    context = "1:subject:2:search"

    await feed_callback(
        dp, bot, f"hw_ed_att_add:7:{context}", 2116, update_id=3
    )
    assert await _state(dp, bot, 2116) == HomeworkEditStates.waiting_for_attachment

    await feed_message(
        dp, bot, None, 2116, update_id=4, photo=photo_sizes(file_size=1024)
    )

    buttons = _buttons(session_fake.sent[-1]["reply_markup"])
    assert f"hw_files_back:7:{context}" in buttons
    assert f"hw_ed_att_add:7:{context}" in buttons
    assert all(not button.startswith("hw_ed_att_del:") for button in buttons)


@pytest.mark.anyio
async def test_attachment_add_from_card_cancel_returns_to_card(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(
        dp, bot, "hw_ed_att_add:7:1:subject:2:search", 2117, update_id=3
    )
    await feed_callback(dp, bot, "hw_ed_cancel:7", 2117, update_id=4)

    card = session_fake.edits[-1]
    assert "<b>📋 Задание</b>" in card["text"]
    assert "files:7:1:subject:2:search" in _buttons(card["reply_markup"])


@pytest.mark.anyio
async def test_files_delete_from_card_keeps_list_context(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(
        dp, bot, "hw_files_del:7:3:1:subject:2:search", 2118, update_id=3
    )

    assert editable_api["delete_attachment"] == [(2118, 3)]
    buttons = _buttons(session_fake.edits[-1]["reply_markup"])
    assert "hw_files_back:7:1:subject:2:search" in buttons
    assert "hw_ed_att_add:7:1:subject:2:search" in buttons


@pytest.mark.anyio
async def test_delete_requires_confirmation_then_deletes(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_del:7", 2115, update_id=3)

    confirm = session_fake.edits[-1]
    assert "Удалить задание?" in confirm["text"]
    assert _buttons(confirm["reply_markup"]) == ["hw_del_ok:7", "hw_del_cancel:7"]
    assert editable_api["delete"] == []

    await feed_callback(dp, bot, "hw_del_ok:7", 2115, update_id=4)

    assert editable_api["delete"] == [(2115, 7)]
    assert session_fake.edits[-1]["text"] == EDIT_DELETE_DONE_TEXT
    # Актуальный список пришёл новым сообщением.
    assert editable_api["list"]


@pytest.mark.anyio
async def test_delete_from_card_with_list_context_deletes(
    dp, bot, session_fake, editable_api
) -> None:
    """Карточка кладёт в callback контекст списка — id должен читаться.

    Регрессия: `split(":", 1)` оставлял в id хвост `:archive:sort:page:source`,
    и подтверждение удаления падало с ValueError ещё до запроса к бэкенду.
    """
    context = "1:subject:2:search"
    await feed_callback(dp, bot, f"hw_del:7:{context}", 2115, update_id=3)

    confirm = session_fake.edits[-1]
    assert _buttons(confirm["reply_markup"]) == [
        f"hw_del_ok:7:{context}",
        f"hw_del_cancel:7:{context}",
    ]

    await feed_callback(dp, bot, f"hw_del_ok:7:{context}", 2115, update_id=4)

    assert editable_api["delete"] == [(2115, 7)]
    assert session_fake.edits[-1]["text"] == EDIT_DELETE_DONE_TEXT


@pytest.mark.anyio
async def test_delete_cancel_returns_to_edit_menu(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_del:7", 2116, update_id=3)
    await feed_callback(dp, bot, "hw_del_cancel:7", 2116, update_id=4)

    assert editable_api["delete"] == []
    assert "Изменить задание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_menu_button_resets_edit_state(
    dp, bot, session_fake, editable_api
) -> None:
    await feed_callback(dp, bot, "hw_ed_subj:7", 2117, update_id=3)
    assert await _state(dp, bot, 2117) == HomeworkEditStates.waiting_for_subject

    await feed_message(dp, bot, BTN_HOMEWORK, 2117, update_id=4)

    assert await _state(dp, bot, 2117) is None
    # Нажатие меню не стало новым предметом.
    assert editable_api["update"] == []


# --- Шаг 25.2: архив и медиа в текстовых FSM-шагах ---


@pytest.mark.anyio
async def test_toggle_in_archive_reloads_archive_not_actual(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Отметка из архива перерисовывает архивный список с той же сортировкой."""
    list_calls: list[tuple] = []

    async def fake_toggle(*args, **kwargs) -> dict:
        return {"completed": True}

    async def fake_list(user_id, include_archived=False, **kwargs):
        list_calls.append((user_id, include_archived, kwargs.get("sort_by")))
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    await feed_callback(dp, bot, "toggle:7:1:subject", 2120)

    assert list_calls == [(2120, True, "subject")]
    callbacks = _buttons(session_fake.edits[-1]["reply_markup"])
    # Кнопка возврата ведёт к актуальным, значит показан именно архив.
    assert "list:archive:0:subject" in callbacks
    assert "hw_card:7:1:subject:0:list" in callbacks


@pytest.mark.anyio
async def test_toggle_old_callback_still_returns_actual_list(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Старый формат `toggle:<id>` остаётся совместимым: актуальные задания."""
    list_calls: list[tuple] = []

    async def fake_toggle(*args, **kwargs) -> dict:
        return {"completed": True}

    async def fake_list(user_id, include_archived=False, **kwargs):
        list_calls.append((user_id, include_archived, kwargs.get("sort_by")))
        return HOMEWORK_ITEMS

    _patch(monkeypatch, toggle_completion=fake_toggle, list_homework=fake_list)

    await feed_callback(dp, bot, "toggle:7", 2121)

    assert list_calls == [(2121, False, "deadline")]


@pytest.mark.anyio
async def test_photo_in_search_state_asks_for_text_and_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_group(user_id: int) -> dict:
        return {"id": 1, "invite_code": "ABC1234", "is_owner": True}

    _patch(monkeypatch, get_my_group=fake_group)

    await feed_message(dp, bot, "/search", 2122)
    assert await _state(dp, bot, 2122) == SearchStates.waiting_for_query

    await feed_message(
        dp, bot, None, 2122, update_id=3, photo=photo_sizes()
    )

    assert session_fake.sent[-1]["text"] == TEXT_EXPECTED_HINT
    # Подсказка не сбрасывает ожидание запроса.
    assert await _state(dp, bot, 2122) == SearchStates.waiting_for_query


@pytest.mark.anyio
async def test_photo_in_clarification_state_asks_for_text_and_keeps_state(
    dp, bot, session_fake, monkeypatch, draft_and_save
) -> None:
    _draft_calls, _save_calls = draft_and_save

    await feed_message(dp, bot, "матан №5", 2123)
    await feed_callback(
        dp,
        bot,
        "hw:clarify",
        2123,
        update_id=3,
        message_id=_draft_message_id(session_fake),
    )
    assert (
        await _state(dp, bot, 2123)
        == HomeworkStates.waiting_for_clarification
    )

    await feed_message(
        dp, bot, None, 2123, update_id=4, photo=photo_sizes()
    )

    assert session_fake.sent[-1]["text"] == TEXT_EXPECTED_HINT
    assert (
        await _state(dp, bot, 2123)
        == HomeworkStates.waiting_for_clarification
    )
