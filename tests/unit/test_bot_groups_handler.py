"""Тесты команды /group и QR-кода приглашения (bot/handlers/groups.py)."""

from __future__ import annotations

import pytest

from bot import api_client
from bot.api_client import ApiError
from bot_shared.texts import SERVICE_UNAVAILABLE_TEXT
from tests.unit.conftest import feed_callback, feed_message

STATUS = {
    "id": 1,
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}

MEMBERS = [
    {
        "telegram_user_id": 3002,
        "full_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 3003,
        "full_name": "Пётр",
        "is_owner": False,
        "can_post": False,
    },
]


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
async def test_group_shows_invite_and_members_with_owner_buttons(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    async def fake_members(*args, **kwargs):
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_get, list_members=fake_members)

    await feed_message(dp, bot, "/group", 3002)

    last = session_fake.sent[-1]
    assert "ABC1234" in last["text"]
    assert "https://t.me/miracle_bot?start=join_ABC1234" in last["text"]
    assert "Политика публикации" in last["text"]
    assert "Название: без названия" in last["text"]
    assert "Ваша роль: владелец" in last["text"]
    assert "Участников: 2" in last["text"]
    # Состав — на отдельном экране, на карточке только счётчик.
    assert "Иван — 👑 владелец" not in last["text"]
    assert _callbacks(last["reply_markup"]) == [
        "grp:members",
        "grp:qr",
        "notif:open",
        "grp:settings",
    ]


@pytest.mark.anyio
async def test_group_screen_for_member_has_no_settings_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return {**STATUS, "is_owner": False, "can_post": True}

    async def fake_members(*args, **kwargs):
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_get, list_members=fake_members)

    await feed_message(dp, bot, "/group", 3003)

    assert _callbacks(session_fake.sent[-1]["reply_markup"]) == [
        "grp:members",
        "grp:qr",
        "notif:open",
        "grp:leave",
    ]


@pytest.mark.anyio
async def test_group_settings_owner_sees_permissions_and_policy(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    async def fake_members(*args, **kwargs):
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_get, list_members=fake_members)

    await feed_callback(dp, bot, "grp:settings", 3002)

    edit = session_fake.edits[-1]
    assert "⚙️ <b>Настройки группы</b>" in edit["text"]
    assert "право публикации" in edit["text"].lower()
    assert _callbacks(edit["reply_markup"]) == [
        "sperm:3003:1:0",
        "spolicy:everyone:0",
        "grp:leave",
        "grp:back",
    ]
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_group_settings_member_gets_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return {**STATUS, "is_owner": False}

    async def fake_members(*args, **kwargs):
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_get, list_members=fake_members)

    await feed_callback(dp, bot, "grp:settings", 3003)

    assert "только владельцу" in session_fake.answered[-1]["text"]
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_group_settings_permission_toggle_refreshes_screen(
    dp, bot, session_fake, monkeypatch
) -> None:
    granted: list[tuple] = []

    async def fake_get(*args, **kwargs):
        return STATUS

    granted_state = {"value": False}

    async def fake_members(*args, **kwargs):
        return [
            {
                "telegram_user_id": 3002,
                "full_name": "Иван",
                "is_owner": True,
                "can_post": True,
            },
            {
                "telegram_user_id": 3003,
                "full_name": "Пётр",
                "is_owner": False,
                "can_post": granted_state["value"],
            },
        ]

    async def fake_permission(requester_id: int, target_id: int, can_post: bool):
        granted.append((requester_id, target_id, can_post))
        granted_state["value"] = can_post
        return {"can_post": can_post}

    _patch(
        monkeypatch,
        get_my_group=fake_get,
        list_members=fake_members,
        set_member_permission=fake_permission,
    )

    await feed_callback(dp, bot, "sperm:3003:1", 3002)

    assert granted == [(3002, 3003, True)]
    # Экран настроек перерисован, кнопка теперь снимает право.
    assert "sperm:3003:0:0" in _callbacks(session_fake.edits[-1]["reply_markup"])
    assert "grp:back" in _callbacks(session_fake.edits[-1]["reply_markup"])


@pytest.mark.anyio
async def test_group_settings_back_returns_group_screen(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return STATUS

    async def fake_members(*args, **kwargs):
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_get, list_members=fake_members)

    await feed_callback(dp, bot, "grp:back", 3002)

    edit = session_fake.edits[-1]
    assert "Участников: 2" in edit["text"]
    assert _callbacks(edit["reply_markup"]) == [
        "grp:members",
        "grp:qr",
        "notif:open",
        "grp:settings",
    ]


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

    assert session_fake.answered[-1]["text"] == SERVICE_UNAVAILABLE_TEXT
