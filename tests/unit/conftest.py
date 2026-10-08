"""Общие заглушки для тестов хендлеров бота.

Сеть не используется: подменяется и Telegram-сессия aiogram (`FakeSession`
вместо `AiohttpSession`), и HTTP-клиент бэкенда (`bot.api_client` — мокается
уже в конкретных тестах). Хендлеры прогоняются через настоящий `Dispatcher`,
поэтому фильтры, FSM и регистрация роутеров проверяются как в продакшене.

aiogram запрещает привязывать один `Router` к двум `Dispatcher`'ам, а роутеры —
модульные константы. Поэтому единый `dp` (scope="session") со всеми роутерами
собирается здесь, а не в отдельных тест-модулях.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.handlers import homework as homework_handlers
from bot.handlers import members as members_handlers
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
        self.actions: list[dict] = []
        self.answered: list[dict] = []
        # Если задано, EditMessageText падает с TelegramBadRequest(text).
        self.edit_error: str | None = None
        # Если задано, SendMessage падает с TelegramBadRequest(text).
        self.send_error: str | None = None

    async def close(self) -> None:  # pragma: no cover — в тестах не зовётся
        pass

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "SendMessage":
            if self.send_error is not None:
                raise TelegramBadRequest(method=method, message=self.send_error)
            self.sent.append(
                {
                    "chat_id": method.chat_id,
                    "text": method.text,
                    "reply_markup": method.reply_markup,
                    "parse_mode": method.parse_mode,
                }
            )
            return None
        if name == "EditMessageText":
            if self.edit_error is not None:
                raise TelegramBadRequest(method=method, message=self.edit_error)
            self.edits.append(
                {
                    "text": method.text,
                    "reply_markup": method.reply_markup,
                    "parse_mode": method.parse_mode,
                }
            )
            return None
        if name == "AnswerCallbackQuery":
            self.answered.append(
                {"text": method.text, "show_alert": method.show_alert}
            )
            return None
        if name == "SendChatAction":
            self.actions.append(
                {"chat_id": method.chat_id, "action": method.action}
            )
            return None
        if name == "GetMe":
            return User(id=42, is_bot=True, first_name="Miracle", username="miracle_bot")
        raise AssertionError(f"Unexpected Telegram method: {name}")

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        yield b""


@pytest.fixture
def session_fake() -> FakeSession:
    return FakeSession()


@pytest.fixture
def bot(session_fake: FakeSession) -> Bot:
    return Bot(token="42:TEST", session=session_fake)


@pytest.fixture(scope="session")
def dp() -> Dispatcher:
    """Единый Dispatcher со всеми роутерами в продакшен-порядке.

    Один на всю сессию: aiogram запрещает привязывать один и тот же `Router`
    (а он модульная константа) к разным `Dispatcher`. Порядок повторяет
    `bot/main.py`: сначала онбординг, затем приём ДЗ, затем управление группой.
    """
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(start_handlers.router)
    dispatcher.include_router(homework_handlers.router)
    dispatcher.include_router(members_handlers.router)
    # bot_username обычно кладётся в workflow_data при старте polling.
    dispatcher.workflow_data["bot_username"] = "miracle_bot"
    return dispatcher


@pytest.fixture(autouse=True)
def _clear_fsm(request: pytest.FixtureRequest):
    """Между тестами чистим FSM-состояния общего `dp`."""
    # Не трогаем тесты, которые не работают с хендлерами: `dp` не создаём.
    if "dp" in request.fixturenames:
        dp = request.getfixturevalue("dp")
        dp.fsm.storage.storage.clear()
    yield


def make_message(
    text: str | None = None,
    user_id: int = 1,
    message_id: int = 1,
    chat_type: str = "private",
    **extra,
) -> Message:
    """Собрать текстовое (или произвольное) сообщение для апдейта."""
    return Message(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="Иван"),
        text=text,
        **extra,
    )


def make_callback(data: str, user_id: int, message: Message) -> CallbackQuery:
    return CallbackQuery(
        id="cb-1",
        from_user=User(id=user_id, is_bot=False, first_name="Иван"),
        chat_instance="ci-1",
        message=message,
        data=data,
    )


async def feed_message(
    dp: Dispatcher,
    bot: Bot,
    text: str | None,
    user_id: int,
    chat_type: str = "private",
    update_id: int = 1,
    **extra,
) -> None:
    update = Update(
        update_id=update_id,
        message=make_message(text, user_id, chat_type=chat_type, **extra),
    )
    await dp.feed_update(bot, update)


async def feed_callback(
    dp: Dispatcher,
    bot: Bot,
    data: str,
    user_id: int,
    text: str = "исходное",
    update_id: int = 2,
) -> None:
    callback = make_callback(data, user_id, make_message(text, user_id))
    await dp.feed_update(bot, Update(update_id=update_id, callback_query=callback))
