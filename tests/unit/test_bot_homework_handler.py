"""Тесты хендлеров приёма ДЗ и списка (bot/handlers/homework.py).

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` с роутерами онбординга и ДЗ — это проверяет, что
`StateFilter(None)` и порядок роутеров не ломают ввод инвайт-кода.
"""

from __future__ import annotations

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from bot import api_client
from bot.api_client import ApiError
from tests.unit.conftest import feed_callback, feed_message


POSTED = {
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


@pytest.mark.anyio
async def test_text_posts_homework_and_reports_deadline(
    dp, bot, session_fake, monkeypatch
) -> None:
    sent: list[tuple] = []

    async def fake_post(user_id: int, raw_text: str) -> dict:
        sent.append((user_id, raw_text))
        return POSTED

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5 стр 12 до 5 октября", 2001)

    assert sent == [(2001, "матан №5 стр 12 до 5 октября")]
    reply = session_fake.sent[-1]["text"]
    assert reply == "Записал: [Математика] №5, стр. 12. Срок: 05.10"
    # Перед ответом бот показывает «печатает».
    assert session_fake.actions and session_fake.actions[-1]["action"] == "typing"


@pytest.mark.anyio
async def test_text_without_deadline_says_so(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_post(*args, **kwargs) -> dict:
        return {**POSTED, "deadline": None}

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2002)

    assert "Срок не указан" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_clarification_reply(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_post(*args, **kwargs) -> dict:
        return {
            **POSTED,
            "subject": None,
            "needs_clarification": True,
            "clarification_question": "какой предмет?",
        }

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "прочитать параграф", 2003)

    reply = session_fake.sent[-1]["text"]
    assert "Не понял, к какому предмету это относится: какой предмет?" in reply
    assert "напишите его заново с предметом" in reply


@pytest.mark.anyio
async def test_duplicate_reply(dp, bot, session_fake, monkeypatch) -> None:
    async def fake_post(*args, **kwargs) -> dict:
        return {**POSTED, "is_duplicate": True}

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2004)

    assert session_fake.sent[-1]["text"] == "Похоже, это уже было: [Математика] №5, стр. 12"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (404, "Сначала нажмите /start"),
        (400, "Вы ещё не в группе."),
        (403, "У вас нет права добавлять задания"),
        (500, "Сервис временно недоступен"),
    ],
)
async def test_api_error_messages(
    dp, bot, session_fake, monkeypatch, status: int, expected: str
) -> None:
    async def fake_post(*args, **kwargs) -> dict:
        raise ApiError(status, "backend says no")

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2010 + status)

    assert expected in session_fake.sent[-1]["text"]
    if status == 400:
        # Для «не в группе» показываем клавиатуру онбординга.
        assert session_fake.sent[-1]["reply_markup"] is not None


@pytest.mark.anyio
async def test_connect_error_reports_service_unavailable(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_post(*args, **kwargs) -> dict:
        raise httpx.ConnectError("connection refused")

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2005)

    assert "Сервис временно недоступен" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_waiting_for_code_does_not_post_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Ввод инвайт-кода в FSM не должен уходить как задание."""
    post_calls: list = []
    joined: list = []

    async def fake_post(*args, **kwargs) -> dict:
        post_calls.append(args)
        return POSTED

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined.append((user_id, invite_code))
        return {
            "invite_code": "ABC1234",
            "posting_policy": "owner_only",
            "is_owner": False,
            "can_post": False,
        }

    _patch(monkeypatch, post_homework=fake_post, join_group=fake_join)

    await feed_callback(dp, bot, "onboarding:join", 2006)
    await feed_message(dp, bot, "abc1234", 2006)

    assert post_calls == []
    assert joined == [(2006, "ABC1234")]


@pytest.mark.anyio
async def test_unknown_command_does_not_post_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    post_calls: list = []

    async def fake_post(*args, **kwargs) -> dict:
        post_calls.append(args)
        return POSTED

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "/unknown", 2007)

    assert post_calls == []
    assert session_fake.sent == []


@pytest.mark.anyio
async def test_group_chat_text_is_ignored(dp, bot, session_fake, monkeypatch) -> None:
    post_calls: list = []

    async def fake_post(*args, **kwargs) -> dict:
        post_calls.append(args)
        return POSTED

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2008, chat_type="group")

    assert post_calls == []
    assert session_fake.sent == []


@pytest.mark.anyio
async def test_non_text_private_message_asks_for_text(
    dp, bot, session_fake, monkeypatch
) -> None:
    _patch(monkeypatch, post_homework=lambda *a, **k: None)

    photo = {
        "file_id": "x",
        "file_unique_id": "u",
        "width": 1,
        "height": 1,
    }
    await feed_message(dp, bot, None, 2009, photo=[photo])

    assert session_fake.sent[-1]["text"] == "Пока принимаю только текст."


@pytest.mark.anyio
async def test_list_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        return None

    _patch(monkeypatch, list_homework=fake_list)

    await feed_message(dp, bot, "/list", 2100)

    assert "Вы ещё не в группе." in session_fake.sent[-1]["text"]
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
    assert (
        session_fake.answered[-1]["text"] == "Что-то пошло не так, попробуйте позже"
    )
    assert session_fake.answered[-1]["show_alert"] is True


@pytest.mark.anyio
async def test_state_preserved_after_homework_text(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Свободный текст без FSM не оставляет состояние."""
    async def fake_post(*args, **kwargs) -> dict:
        return POSTED

    _patch(monkeypatch, post_homework=fake_post)

    await feed_message(dp, bot, "матан №5", 2106)

    key = StorageKey(bot_id=bot.id, chat_id=2106, user_id=2106)
    assert await dp.fsm.storage.get_state(key) is None
