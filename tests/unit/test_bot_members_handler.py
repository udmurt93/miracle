"""Тесты хендлеров управления группой (bot/handlers/members.py).

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` со всеми роутерами — это проверяет, что `/members` не
перехватывается broad-хендлером свободного текста из `homework.py`.
"""

from __future__ import annotations

import httpx
import pytest

from bot import api_client
from bot.api_client import ApiError
from tests.unit.conftest import feed_callback, feed_message


GROUP_STATUS = {
    "id": 1,
    "invite_code": "ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}

MEMBERS = [
    {
        "telegram_user_id": 1001,
        "full_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 1002,
        "full_name": "Пётр",
        "is_owner": False,
        "can_post": False,
    },
]


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


def _button_labels(markup) -> list[str]:
    return [row[0].text for row in markup.inline_keyboard]


@pytest.mark.anyio
async def test_owner_sees_members_list(dp, bot, session_fake, monkeypatch) -> None:
    async def fake_status(user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_members(user_id: int) -> list[dict]:
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_status, list_members=fake_members)

    await feed_message(dp, bot, "/members", 1001)

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert "Участники группы" in last["text"]
    assert "1. Иван — 👑 владелец" in last["text"]
    assert "2. Пётр — 👀 только чтение" in last["text"]
    callbacks = [
        button.callback_data
        for row in last["reply_markup"].inline_keyboard
        for button in row
    ]
    assert callbacks == [
        "mperm:t:1002:1:0",
        "mkick:t:1002:0",
        "grp:back",
    ]


@pytest.mark.anyio
async def test_non_owner_sees_members_list(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": False}

    async def fake_members(user_id: int) -> list[dict]:
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_status, list_members=fake_members)

    await feed_message(dp, bot, "/members", 1002)

    assert "Участники группы" in session_fake.sent[-1]["text"]
    assert "1. Иван — 👑 владелец" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_members_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(user_id: int):
        return None

    async def fake_members(user_id: int) -> list[dict]:
        calls.append(user_id)
        return MEMBERS

    _patch(monkeypatch, get_my_group=fake_status, list_members=fake_members)

    await feed_message(dp, bot, "/members", 3001)

    assert "Вы не в группе" in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None
    # Без группы состав даже не запрашиваем.
    assert calls == []


@pytest.mark.anyio
async def test_members_reports_service_unavailable_on_connect_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(user_id: int):
        raise httpx.ConnectError("connection refused")

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_message(dp, bot, "/members", 3002)

    assert "Сервис временно недоступен" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_perm_callback_grants_and_notifies_member(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_permission(requester_id: int, target_id: int, can_post: bool) -> dict:
        calls.append((requester_id, target_id, can_post))
        return {"can_post": can_post}

    async def fake_status(user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_members(user_id: int) -> list[dict]:
        return [MEMBERS[0], {**MEMBERS[1], "can_post": True}]

    _patch(
        monkeypatch,
        set_member_permission=fake_permission,
        get_my_group=fake_status,
        list_members=fake_members,
    )

    await feed_callback(dp, bot, "perm:1002:1", 1001)

    assert calls == [(1001, 1002, True)]
    # Участнику ушло уведомление в личку.
    assert session_fake.sent[-1]["chat_id"] == 1002
    assert session_fake.sent[-1]["text"] == "Владелец разрешил вам вести ДЗ группы"
    # Сообщение перерисовано как информационный состав с новой ролью.
    assert session_fake.edits[-1]["parse_mode"] == "HTML"
    assert "Пётр — ✏️ ведёт ДЗ группы" in session_fake.edits[-1]["text"]
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_perm_callback_revokes_without_notification(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_permission(requester_id: int, target_id: int, can_post: bool) -> dict:
        calls.append((requester_id, target_id, can_post))
        return {"can_post": can_post}

    async def fake_status(user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_members(user_id: int) -> list[dict]:
        return [MEMBERS[0], {**MEMBERS[1], "can_post": True}]

    _patch(
        monkeypatch,
        set_member_permission=fake_permission,
        get_my_group=fake_status,
        list_members=fake_members,
    )

    await feed_callback(dp, bot, "perm:1002:0", 1001)

    assert calls == [(1001, 1002, False)]
    # Снятие права никому не анонсируем.
    assert session_fake.sent == []
    assert session_fake.edits[-1]["parse_mode"] == "HTML"


@pytest.mark.anyio
async def test_perm_callback_403_shows_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_permission(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can do this")

    _patch(monkeypatch, set_member_permission=fake_permission)

    await feed_callback(dp, bot, "perm:1002:1", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_perm_callback_ignores_notification_failure(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_permission(*args, **kwargs) -> dict:
        return {"can_post": True}

    async def fake_status(user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_members(user_id: int) -> list[dict]:
        return MEMBERS

    _patch(
        monkeypatch,
        set_member_permission=fake_permission,
        get_my_group=fake_status,
        list_members=fake_members,
    )
    # Участник ни разу не открывал бота: Telegram запрещает писать ему первым.
    session_fake.send_error = "Forbidden: bot can't initiate conversation with a user"

    await feed_callback(dp, bot, "perm:1002:1", 1001)

    # Ошибка уведомления проглочена, список всё равно перерисован.
    assert session_fake.edits[-1]["parse_mode"] == "HTML"
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_policy_callback_sets_policy_and_redraws(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_policy(requester_id: int, policy: str) -> dict:
        calls.append((requester_id, policy))
        return {"posting_policy": policy}

    async def fake_status(user_id: int) -> dict:
        return {**GROUP_STATUS, "posting_policy": "everyone"}

    async def fake_members(user_id: int) -> list[dict]:
        return MEMBERS

    _patch(
        monkeypatch,
        set_policy=fake_policy,
        get_my_group=fake_status,
        list_members=fake_members,
    )

    await feed_callback(dp, bot, "policy:everyone", 1001)

    assert calls == [(1001, "everyone")]
    edited = session_fake.edits[-1]
    assert "Участники группы" in edited["text"]
    assert "2. Пётр — 👀 только чтение" in edited["text"]
    back = edited["reply_markup"].inline_keyboard[-1][0]
    assert back.callback_data == "grp:back"
    assert session_fake.answered[-1]["text"] is None


@pytest.mark.anyio
async def test_policy_callback_ignores_message_not_modified(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_policy(*args, **kwargs) -> dict:
        return {"posting_policy": "everyone"}

    async def fake_status(user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_members(user_id: int) -> list[dict]:
        return MEMBERS

    _patch(
        monkeypatch,
        set_policy=fake_policy,
        get_my_group=fake_status,
        list_members=fake_members,
    )
    session_fake.edit_error = "Bad Request: message is not modified"

    await feed_callback(dp, bot, "policy:everyone", 1001)

    assert session_fake.answered[-1]["text"] is None
