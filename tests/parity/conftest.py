"""Заглушки стенда паритета.

Ни `.env`, ни БД, ни сети: весь `bot.api_client` запечатан (любое обращение к
неописанному методу падает), а используемые методы подменены `FakeBackend`.
Telegram-хендлеры гоняются через боевой `Dispatcher` из `bot/main.py`.
"""

from __future__ import annotations

import inspect

import pytest

from bot import api_client
from bot import main as bot_main
from tests.parity.harness import FakeBackend, TgTransport, VkTransport


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def dp():
    """Боевой Dispatcher TG-бота: те же роутеры и FSM, что в продакшене."""
    bot_main.dp.workflow_data["bot_username"] = "miracle_bot"
    return bot_main.dp


@pytest.fixture(autouse=True)
def clear_fsm(dp):
    dp.fsm.storage.storage.clear()
    yield


async def _sealed_backend(*args, **kwargs):
    raise AssertionError(
        "Стенд паритета обратился к реальному backend/api_client: "
        "добавьте метод в FakeBackend (tests/parity/harness.py)"
    )


@pytest.fixture(autouse=True)
def sealed_backend(monkeypatch):
    """Запретить любые реальные HTTP-вызовы бэкенда из тестов паритета."""
    for name, value in vars(api_client).items():
        if inspect.iscoroutinefunction(value):
            monkeypatch.setattr(api_client, name, _sealed_backend)


@pytest.fixture
def backend(sealed_backend, monkeypatch) -> FakeBackend:
    fake = FakeBackend()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def tg(dp) -> TgTransport:
    return TgTransport(dp)


@pytest.fixture
def vk() -> VkTransport:
    return VkTransport()
