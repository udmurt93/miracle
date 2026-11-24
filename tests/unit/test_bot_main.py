"""Тесты запуска и остановки бота (bot/main.py).

Telegram не вызывается: используется `FakeSession` из conftest, а polling
подменяется заглушкой. Проверяем то, что видно снаружи — публикацию команд,
поведение при недоступном бэкенде и освобождение ресурсов при остановке.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiogram.types import BotCommandScopeAllPrivateChats

from bot import main as bot_main


@pytest.mark.anyio
async def test_setup_bot_commands_publishes_seven_private_commands(
    bot, session_fake
) -> None:
    await bot_main.setup_bot_commands(bot)

    call = session_fake.commands[-1]
    assert [command.command for command in call["commands"]] == [
        "start",
        "group",
        "list",
        "search",
        "schedule",
        "leave",
        "members",
    ]
    assert [command.description for command in call["commands"]] == [
        "Начало",
        "Группа и приглашение",
        "Список заданий",
        "Поиск заданий",
        "Расписание",
        "Выйти из группы",
        "Участники и права",
    ]
    assert isinstance(call["scope"], BotCommandScopeAllPrivateChats)


@pytest.mark.anyio
async def test_main_closes_client_and_session_on_stop(
    bot, session_fake, monkeypatch
) -> None:
    closed: list[bool] = []

    async def fake_ping_backend() -> bool:
        return True

    async def fake_close_client() -> None:
        closed.append(True)

    async def fake_start_polling(*args, **kwargs):
        raise RuntimeError("polling stopped")

    monkeypatch.setattr(bot_main, "Bot", lambda **kwargs: bot)
    monkeypatch.setattr(
        bot_main,
        "settings",
        SimpleNamespace(telegram_bot_token="42:TEST", backend_url="http://test"),
    )
    monkeypatch.setattr(bot_main.api_client, "ping_backend", fake_ping_backend)
    monkeypatch.setattr(bot_main.api_client, "close_client", fake_close_client)
    monkeypatch.setattr(bot_main.dp, "start_polling", fake_start_polling)

    with pytest.raises(RuntimeError):
        await bot_main.main()

    # Оба ресурса освобождены, несмотря на падение polling.
    assert closed == [True]
    assert session_fake.closed is True


@pytest.mark.anyio
async def test_main_starts_even_if_backend_is_unreachable(
    bot, session_fake, monkeypatch
) -> None:
    started: list[dict] = []

    async def fake_ping_backend() -> bool:
        return False

    async def fake_close_client() -> None:
        return None

    async def fake_start_polling(*args, **kwargs) -> None:
        started.append(kwargs)

    monkeypatch.setattr(bot_main, "Bot", lambda **kwargs: bot)
    monkeypatch.setattr(
        bot_main,
        "settings",
        SimpleNamespace(telegram_bot_token="42:TEST", backend_url="http://test"),
    )
    monkeypatch.setattr(bot_main.api_client, "ping_backend", fake_ping_backend)
    monkeypatch.setattr(bot_main.api_client, "close_client", fake_close_client)
    monkeypatch.setattr(bot_main.dp, "start_polling", fake_start_polling)

    # Недоступный бэкенд — только предупреждение в лог, бот всё равно стартует.
    await bot_main.main()

    assert len(started) == 1
    # bot_username уходит в workflow_data (нужен для deep-link ссылок).
    assert started[0]["bot_username"] == "miracle_bot"
    # allowed_updates — из реально зарегистрированных хендлеров, без служебных
    # типов вроде "error".
    assert set(started[0]["allowed_updates"]) == {"message", "callback_query"}


@pytest.mark.anyio
async def test_main_requires_token(monkeypatch) -> None:
    monkeypatch.setattr(
        bot_main,
        "settings",
        SimpleNamespace(telegram_bot_token="", backend_url="http://test"),
    )

    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        await bot_main.main()
