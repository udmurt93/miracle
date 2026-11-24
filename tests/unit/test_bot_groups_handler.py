"""Тесты команды /group и QR-кода приглашения (bot/handlers/groups.py)."""

from __future__ import annotations

import pytest

from bot import api_client
from bot.api_client import ApiError
from tests.unit.conftest import feed_callback, feed_message

STATUS = {
    "id": 1,
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


def _callbacks(markup) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


@pytest.mark.anyio
async def test_group_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_message(dp, bot, "/group", 3001)

    last = session_fake.sent[-1]
    assert "не в группе" in last["text"]
    assert _callbacks(last["reply_markup"]) == [
        "onboarding:create",
        "onboarding:join",
    ]


@pytest.mark.anyio
async def test_group_shows_code_link_and_qr_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_message(dp, bot, "/group", 3002)

    last = session_fake.sent[-1]
    assert "ABC1234" in last["text"]
    assert "https://t.me/miracle_bot?start=join_ABC1234" in last["text"]
    assert _callbacks(last["reply_markup"]) == ["grp:qr"]


@pytest.mark.anyio
async def test_qr_callback_sends_photo_with_caption(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    async def fake_qr(*args, **kwargs) -> bytes:
        return b"\x89PNG\r\n\x1a\nfake"

    _patch(monkeypatch, get_my_group=fake_get, get_group_qr=fake_qr)

    await feed_callback(dp, bot, "grp:qr", 3003)

    last = session_fake.sent[-1]
    assert last["method"] == "SendPhoto"
    assert "ABC1234" in last["text"]
    assert "https://t.me/miracle_bot?start=join_ABC1234" in last["text"]
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_qr_callback_without_group_alerts(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_callback(dp, bot, "grp:qr", 3004)

    assert "не в группе" in session_fake.answered[-1]["text"]
    assert session_fake.answered[-1]["show_alert"] is True


@pytest.mark.anyio
async def test_qr_callback_backend_error_alerts(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    async def fake_qr(*args, **kwargs) -> bytes:
        raise ApiError(500, "boom")

    _patch(monkeypatch, get_my_group=fake_get, get_group_qr=fake_qr)

    await feed_callback(dp, bot, "grp:qr", 3005)

    assert "Не удалось получить QR-код" in session_fake.answered[-1]["text"]
