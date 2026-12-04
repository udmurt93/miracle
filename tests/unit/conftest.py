"""Общие заглушки для тестов хендлеров бота.

Сеть не используется: подменяется и Telegram-сессия aiogram (`FakeSession`
вместо `AiohttpSession`), и HTTP-клиент бэкенда (`bot.api_client` — мокается
уже в конкретных тестах). Хендлеры прогоняются через настоящий `Dispatcher`,
поэтому фильтры, FSM и регистрация роутеров проверяются как в продакшене.

aiogram запрещает привязывать один `Router` к двум `Dispatcher`'ам, а роутеры —
модульные константы. Поэтому тесты используют тот же `Dispatcher`, что собирает
`bot/main.py` (см. фикстуру `dp`), а не собственную копию.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot import api_client
from bot import main as bot_main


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
        self.commands: list[dict] = []
        # True после close(): проверяется в тестах остановки бота.
        self.closed = False
        # Если задано, EditMessageText падает с TelegramBadRequest(text).
        self.edit_error: str | None = None
        # Если задано, SendMessage падает с TelegramBadRequest(text).
        self.send_error: str | None = None
        # id для следующих отправленных сообщений: как в Telegram, у каждого
        # сообщения он свой. Нужен там, где код различает сообщения (кнопки
        # подтверждения ДЗ привязаны к конкретному предпросмотру).
        self.next_message_id = 1

    async def close(self) -> None:
        self.closed = True

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "SetMyCommands":
            self.commands.append(
                {"commands": method.commands, "scope": method.scope}
            )
            return None
        if name == "SendMessage":
            if self.send_error is not None:
                raise TelegramBadRequest(method=method, message=self.send_error)
            # Настоящий Telegram отвечает объектом Message — заглушка тоже,
            # иначе код не смог бы узнать id отправленного сообщения.
            sent_message = Message(
                message_id=self.next_message_id,
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type=ChatType.PRIVATE),
                text=method.text,
            )
            self.next_message_id += 1
            self.sent.append(
                {
                    "method": name,
                    "message_id": sent_message.message_id,
                    "chat_id": method.chat_id,
                    "text": method.text,
                    "reply_markup": method.reply_markup,
                    "parse_mode": method.parse_mode,
                }
            )
            return sent_message
        if name in ("SendPhoto", "SendDocument"):
            # Отправка вложения по `file_id` (Шаг 12.2). Возвращаем настоящий
            # `Message`, как и для текста, и пишем в тот же журнал `sent`:
            # тестам важно видеть порядок отправок вперемешку с текстом.
            sent_message = Message(
                message_id=self.next_message_id,
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type=ChatType.PRIVATE),
            )
            self.next_message_id += 1
            file_id = method.photo if name == "SendPhoto" else method.document
            self.sent.append(
                {
                    "method": name,
                    "message_id": sent_message.message_id,
                    "chat_id": method.chat_id,
                    "text": method.caption,
                    "reply_markup": getattr(method, "reply_markup", None),
                    "parse_mode": method.parse_mode,
                    "file_id": file_id,
                }
            )
            return sent_message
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
    """Боевой Dispatcher бота — ровно тот, что собирает `bot/main.py`.

    Собственную копию собрать нельзя: aiogram запрещает привязывать один и тот
    же `Router` (а он модульная константа) к двум `Dispatcher`'ам, и `bot.main`
    при импорте уже привязывает их к своему. Заодно тесты идут через настоящую
    сборку роутеров, включая глобальный обработчик ошибок.
    """
    # bot_username обычно кладётся в workflow_data при старте polling.
    bot_main.dp.workflow_data["bot_username"] = "miracle_bot"
    return bot_main.dp


@pytest.fixture(autouse=True)
def _offline_profile_sync(request: pytest.FixtureRequest, monkeypatch):
    """Не пускать middleware профиля в сеть из тестов хендлеров.

    `test_bot_main` вызывает `main()`, который подключает ProfileSyncMiddleware
    к общему `dp` — и дальше любой апдейт пытался бы сходить в бэкенд.
    Тесты самого API-клиента и middleware подменяют функцию сами, поэтому
    для них фикстура ничего не делает.
    """
    if request.module.__name__.endswith("test_bot_api_client"):
        yield
        return

    async def fake_update_profile(*args, **kwargs) -> dict:
        return {}

    monkeypatch.setattr(api_client, "update_profile", fake_update_profile)
    yield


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


def photo_sizes(
    file_id: str = "photo-file-id", file_size: int | None = None
) -> list[dict]:
    """Превью фото, как в апдейте Telegram: последним идёт самое большое.

    Хендлер берёт `message.photo[-1]`, поэтому в тестах важен именно последний
    элемент и именно у него — `file_id` и `file_size`.
    """
    sizes: list[dict] = [
        {
            "file_id": "photo-small",
            "file_unique_id": "u-photo-small",
            "width": 90,
            "height": 60,
        }
    ]
    largest: dict = {
        "file_id": file_id,
        "file_unique_id": "u-photo-large",
        "width": 1280,
        "height": 720,
    }
    if file_size is not None:
        largest["file_size"] = file_size
    sizes.append(largest)
    return sizes


def document_object(
    file_id: str = "document-file-id",
    file_size: int | None = None,
    file_name: str = "homework.pdf",
) -> dict:
    """Документ для апдейта: `message.document`."""
    payload: dict = {
        "file_id": file_id,
        "file_unique_id": "u-document",
        "file_name": file_name,
        "mime_type": "application/pdf",
    }
    if file_size is not None:
        payload["file_size"] = file_size
    return payload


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
    message_id: int = 1,
) -> None:
    """Скормить диспетчеру нажатие кнопки.

    `message_id` — сообщение, к которому привязана кнопка. По умолчанию 1, но
    там, где код сверяет сообщение с сохранённым (кнопки подтверждения ДЗ),
    нужно передавать реальный id предпросмотра из `session_fake.sent`.
    """
    callback = make_callback(
        data, user_id, make_message(text, user_id, message_id=message_id)
    )
    await dp.feed_update(bot, Update(update_id=update_id, callback_query=callback))
