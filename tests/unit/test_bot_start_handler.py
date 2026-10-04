"""Тесты онбординг-хендлеров бота (bot/handlers/start.py).

Сеть не используется вообще: подменяются и HTTP-клиент бэкенда
(`bot.api_client`), и Telegram-сессия aiogram (`FakeSession` вместо
`AiohttpSession`). Хендлеры прогоняются через настоящий `Dispatcher`,
поэтому фильтры, FSM и регистрация роутера проверяются как в продакшене.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot import api_client
from bot.api_client import ApiError
from bot.handlers import start as start_handlers


@pytest.fixture
def anyio_backend() -> str:
    """Гоняем только asyncio-backend: trio в проекте не используется."""
    return "asyncio"


class FakeSession(BaseSession):
    """Заглушка сессии aiogram: записывает методы, ничего не отправляет."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answered: int = 0

    async def close(self) -> None:  # pragma: no cover — в тестах не зовётся
        pass

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "SendMessage":
            self.sent.append(
                {
                    "chat_id": method.chat_id,
                    "text": method.text,
                    "reply_markup": method.reply_markup,
                }
            )
            return None
        if name == "EditMessageText":
            self.edits.append(
                {"text": method.text, "reply_markup": method.reply_markup}
            )
            return None
        if name == "AnswerCallbackQuery":
            self.answered += 1
            return None
        if name == "GetMe":
            return User(id=42, is_bot=True, first_name="Miracle", username="miracle_bot")
        raise AssertionError(f"Unexpected Telegram method: {name}")

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        yield b""


@pytest.fixture(scope="module")
def session_fake() -> FakeSession:
    return FakeSession()


@pytest.fixture(scope="module")
def bot(session_fake: FakeSession) -> Bot:
    return Bot(token="42:TEST", session=session_fake)


@pytest.fixture(scope="module")
def dp() -> Dispatcher:
    """Dispatcher — один на модуль.

    aiogram запрещает подключать один и тот же Router к двум Dispatcher'ам,
    а `bot/handlers/start.py` держит роутер модульной константой. Поэтому
    Dispatcher создаётся один раз, а между тестами сбрасывается только
    накопленный мусор (журнал отправок и состояния FSM).
    """
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(start_handlers.router)
    # bot_username обычно кладётся в workflow_data при старте polling.
    dispatcher.workflow_data["bot_username"] = "miracle_bot"
    return dispatcher


@pytest.fixture(autouse=True)
def _reset_state(session_fake: FakeSession, dp: Dispatcher):
    session_fake.sent.clear()
    session_fake.edits.clear()
    session_fake.answered = 0
    dp.fsm.storage.storage.clear()
    yield


def make_message(text: str, user_id: int, message_id: int = 1) -> Message:
    return Message(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Иван"),
        text=text,
    )


def make_callback(data: str, user_id: int, message: Message) -> CallbackQuery:
    return CallbackQuery(
        id="cb-1",
        from_user=User(id=user_id, is_bot=False, first_name="Иван"),
        chat_instance="ci-1",
        message=message,
        data=data,
    )


async def feed_message(dp: Dispatcher, bot: Bot, text: str, user_id: int) -> None:
    update = Update(update_id=1, message=make_message(text, user_id))
    await dp.feed_update(bot, update)


async def feed_callback(
    dp: Dispatcher, bot: Bot, data: str, user_id: int, text: str = "исходное"
) -> None:
    callback = make_callback(data, user_id, make_message(text, user_id))
    await dp.feed_update(bot, Update(update_id=2, callback_query=callback))


STATUS = {
    "invite_code": "ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


@pytest.mark.anyio
async def test_start_without_group_shows_onboarding_keyboard(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1001)

    assert len(session_fake.sent) == 1
    markup = session_fake.sent[0]["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert callbacks == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_start_with_deeplink_joins_and_shows_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    joined_with: list[tuple] = []

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined_with.append((user_id, invite_code))
        return {**STATUS, "is_owner": False, "can_post": False}

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start abc1234", 1002)

    assert joined_with == [(1002, "ABC1234")]
    assert "ABC1234" in session_fake.sent[-1]["text"]
    assert "miracle_bot?start=ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_start_with_deeplink_unknown_code_shows_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(*args, **kwargs) -> dict:
        raise ApiError(404, "Invite code 'ZZZ' not found")

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start ZZZ", 1003)

    last = session_fake.sent[-1]
    assert "не найден" in last["text"]
    assert last["reply_markup"] is not None


@pytest.mark.anyio
async def test_start_with_deeplink_when_already_in_group_ignores_code(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Deep-link не должен дёргать join, если юзер уже в группе."""
    join_calls: list = []

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_join(*args, **kwargs) -> dict:
        join_calls.append(args)
        return STATUS

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start ABC1234", 1004)

    assert join_calls == []
    assert "ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_callback_create_group_success_shows_owner_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_create(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, create_group=fake_create)

    await feed_callback(dp, bot, "onboarding:create", 1011)

    last = session_fake.edits[-1]["text"]
    assert "ABC1234" in last
    assert "владелец" in last
    assert session_fake.answered == 1


@pytest.mark.anyio
async def test_callback_create_group_409_shows_current_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_create(*args, **kwargs) -> dict:
        raise ApiError(409, "Вы уже состоите в группе ABC1234")

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, create_group=fake_create, get_my_group=fake_get)

    await feed_callback(dp, bot, "onboarding:create", 1005)

    last = session_fake.edits[-1]["text"]
    assert "уже состоите в группе" in last
    assert "ABC1234" in last


@pytest.mark.anyio
async def test_waiting_for_code_joins_with_uppercased_code(
    dp, bot, session_fake, monkeypatch
) -> None:
    joined_with: list[tuple] = []

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined_with.append((user_id, invite_code))
        return STATUS

    _patch(monkeypatch, join_group=fake_join)

    # Сначала кнопка «Присоединиться по коду» переводит в состояние.
    await feed_callback(dp, bot, "onboarding:join", 1006)
    # Затем пользователь присылает код строчными буквами.
    await feed_message(dp, bot, "  abc1234 ", 1006)

    assert joined_with == [(1006, "ABC1234")]
    assert "ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_waiting_for_code_unknown_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_join(*args, **kwargs) -> dict:
        raise ApiError(404, "not found")

    _patch(monkeypatch, join_group=fake_join)

    await feed_callback(dp, bot, "onboarding:join", 1007)
    await feed_message(dp, bot, "WRONG", 1007)

    assert "Код не найден" in session_fake.sent[-1]["text"]
    # Состояние сохранилось: повторный ввод снова обрабатывается как код.
    key = StorageKey(bot_id=bot.id, chat_id=1007, user_id=1007)
    assert (
        await dp.fsm.storage.get_state(key) == "OnboardingStates:waiting_for_code"
    )


@pytest.mark.anyio
async def test_leave_without_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_message(dp, bot, "/leave", 1008)

    assert "не в группе" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_leave_confirm_calls_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    left_ids: list[int] = []

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_leave(user_id: int) -> bool:
        left_ids.append(user_id)
        return True

    _patch(monkeypatch, get_my_group=fake_get, leave_group=fake_leave)

    await feed_message(dp, bot, "/leave", 1009)
    assert session_fake.sent[-1]["reply_markup"] is not None

    await feed_callback(dp, bot, "leave:confirm", 1009)

    assert left_ids == [1009]
    assert "вышли из группы" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_leave_cancel_does_not_call_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    leave_calls: list = []

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_leave(user_id: int) -> bool:
        leave_calls.append(user_id)
        return True

    _patch(monkeypatch, get_my_group=fake_get, leave_group=fake_leave)

    await feed_message(dp, bot, "/leave", 1010)
    await feed_callback(dp, bot, "leave:cancel", 1010)

    assert leave_calls == []
    assert "отменён" in session_fake.edits[-1]["text"]
