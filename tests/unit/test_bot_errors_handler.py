"""Тесты глобального обработчика ошибок (bot/handlers/errors.py).

Ошибка поднимается из настоящего хендлера (`/list` и колбэк отметки), чтобы
проверить связку «хендлер → ErrorsMiddleware → обработчик ошибок» на живом
`Dispatcher`, а не вызовом функции напрямую.
"""

from __future__ import annotations

import logging

import pytest

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import GENERIC_ERROR_TEXT, SERVICE_UNAVAILABLE_TEXT
from tests.unit.conftest import feed_callback, feed_message


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


async def _boom(*args, **kwargs):
    """Ошибка, которую хендлеры не ловят (не ApiError и не httpx)."""
    raise ValueError("unexpected backend payload")


@pytest.mark.anyio
async def test_error_on_message_answers_user_and_logs_stack(
    dp, bot, session_fake, monkeypatch, caplog
) -> None:
    _patch(monkeypatch, list_homework=_boom)

    with caplog.at_level(logging.ERROR, logger="miracle.bot.errors"):
        await feed_message(dp, bot, "/list", 4001)

    assert session_fake.sent[-1]["text"] == GENERIC_ERROR_TEXT
    records = [record for record in caplog.records if record.name == "miracle.bot.errors"]
    # Ошибка залогирована вместе со стеком.
    assert records
    assert records[-1].exc_info is not None


@pytest.mark.anyio
async def test_error_on_callback_answers_with_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    _patch(monkeypatch, toggle_completion=_boom)

    await feed_callback(dp, bot, "toggle:7", 4002)

    assert session_fake.answered[-1]["text"] == GENERIC_ERROR_TEXT
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_error_handler_survives_failed_reply(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Если ответить не удалось, наружу всё равно ничего не летит."""
    _patch(monkeypatch, list_homework=_boom)
    session_fake.send_error = "Bad Request: chat not found"

    # Исключение не должно прорваться из feed_update: polling продолжается.
    await feed_message(dp, bot, "/list", 4003)

    assert session_fake.sent == []


@pytest.mark.anyio
async def test_error_5xx_reports_service_unavailable(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def _service(*args, **kwargs):
        raise ApiError(503, "backend down")

    _patch(monkeypatch, list_homework=_service)

    await feed_message(dp, bot, "/list", 4004)

    assert session_fake.sent[-1]["text"] == SERVICE_UNAVAILABLE_TEXT


@pytest.mark.anyio
async def test_error_api_4xx_reports_generic(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def _bad_request(*args, **kwargs):
        raise ApiError(418, "teapot")

    _patch(monkeypatch, list_homework=_bad_request)

    await feed_message(dp, bot, "/list", 4005)

    assert session_fake.sent[-1]["text"] == GENERIC_ERROR_TEXT
