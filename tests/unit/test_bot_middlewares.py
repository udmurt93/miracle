"""Тесты middleware синхронизации профиля (bot/middlewares.py).

Сеть не используется: `api_client.update_profile` подменяется заглушкой,
а «событие» — простым объектом с `from_user`, как у Message/CallbackQuery.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bot import api_client
from bot.middlewares import ProfileSyncMiddleware


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _user(
    user_id: int = 1,
    first_name: str | None = "Иван",
    username: str | None = "ivan",
) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, first_name=first_name, username=username)


async def _run(middleware: ProfileSyncMiddleware, user: SimpleNamespace) -> str:
    """Прогнать middleware с событием и вернуть результат хендлера."""

    async def handler(event, data):
        return "handled"

    event = SimpleNamespace(from_user=user)
    return await middleware(handler, event, {})


@pytest.mark.anyio
async def test_profile_sent_once_and_then_cached(monkeypatch) -> None:
    calls: list[tuple] = []

    async def fake_update(user_id, *, first_name=None, username=None) -> dict:
        calls.append((user_id, first_name, username))
        return {}

    monkeypatch.setattr(api_client, "update_profile", fake_update)
    middleware = ProfileSyncMiddleware()
    user = _user()

    assert await _run(middleware, user) == "handled"
    assert await _run(middleware, user) == "handled"

    assert calls == [(1, "Иван", "ivan")]


@pytest.mark.anyio
async def test_profile_resent_when_username_or_first_name_changes(monkeypatch) -> None:
    calls: list[tuple] = []

    async def fake_update(user_id, *, first_name=None, username=None) -> dict:
        calls.append((user_id, first_name, username))
        return {}

    monkeypatch.setattr(api_client, "update_profile", fake_update)
    middleware = ProfileSyncMiddleware()

    await _run(middleware, _user(username="ivan"))
    await _run(middleware, _user(username="ivan_new"))
    await _run(middleware, _user(first_name="Пётр", username="ivan_new"))

    assert calls == [
        (1, "Иван", "ivan"),
        (1, "Иван", "ivan_new"),
        (1, "Пётр", "ivan_new"),
    ]


@pytest.mark.anyio
async def test_api_error_does_not_break_update_and_is_retried(monkeypatch) -> None:
    calls: list[tuple] = []

    async def failing_update(user_id, *, first_name=None, username=None) -> dict:
        calls.append((user_id, first_name, username))
        raise RuntimeError("backend is down")

    monkeypatch.setattr(api_client, "update_profile", failing_update)
    middleware = ProfileSyncMiddleware()
    user = _user()

    # Ошибка синхронизации не всплывает наружу и не ломает обработку апдейта.
    assert await _run(middleware, user) == "handled"
    assert await _run(middleware, user) == "handled"

    # Неудача не кэшируется: следующий апдейт попробует снова.
    assert calls == [(1, "Иван", "ivan"), (1, "Иван", "ivan")]


@pytest.mark.anyio
async def test_event_without_from_user_skips_sync(monkeypatch) -> None:
    calls: list[tuple] = []

    async def fake_update(*args, **kwargs) -> dict:
        calls.append((args, kwargs))
        return {}

    monkeypatch.setattr(api_client, "update_profile", fake_update)
    middleware = ProfileSyncMiddleware()

    async def handler(event, data):
        return "handled"

    assert await middleware(handler, SimpleNamespace(), {}) == "handled"
    assert calls == []
