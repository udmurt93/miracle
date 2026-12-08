"""Интеграционные сценарии VK-бота поверх реального FastAPI (Шаг 27.3).

Бэкенд — настоящий: запросы идут через `httpx.ASGITransport` в приложение с
тестовой SQLite-сессией. VK API подменён заглушкой, поэтому сценарии
(старт, создание группы, вход по коду, QR, права, выход) проверяют реальные
контракты `bot.api_client` ↔ `backend.app` для `vk_user_id`.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest

from backend.app.db import get_db
from backend.app.main import app
from bot import api_client
from vk_bot.bot import VkBot
from vk_bot.fsm import Fsm
from vk_bot.longpoll import VkCallback, VkMessage
from vk_bot.profiles import ProfileSync

VK_USER = 8101
TG_USER = 9101
VK_APP_ID = 51234567


class FakeVk:
    """Duck-typed VkApi: сообщения и файлы остаются в памяти теста."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answers: list[dict] = []
        self.uploads: list[bytes] = []

    async def send_message(self, peer_id, text, keyboard=None, attachment=None):
        self.sent.append(
            {
                "peer_id": peer_id,
                "text": text,
                "keyboard": keyboard,
                "attachment": attachment,
            }
        )
        return len(self.sent)

    async def edit_message(self, peer_id, **kwargs):
        self.edits.append({"peer_id": peer_id, **kwargs})
        return True

    async def send_event_answer(self, event_id, user_id, peer_id, event_data=None):
        self.answers.append(
            {
                "event_id": event_id,
                "user_id": user_id,
                "peer_id": peer_id,
                "event_data": event_data,
            }
        )
        return True

    async def get_user(self, user_id):
        return {
            "id": user_id,
            "first_name": "Ваня",
            "last_name": "Вконтактов",
            "screen_name": "vanya",
        }

    async def upload_photo(self, file_bytes, **kwargs):
        self.uploads.append(file_bytes)
        return "photo1_2"

    async def download_bytes(self, url: str) -> bytes:  # pragma: no cover
        return b""


@asynccontextmanager
async def backend_client(session_factory, monkeypatch):
    """Настоящее приложение через ASGI-транспорт вместо локального сервера."""

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    previous = api_client._client
    api_client._client = client
    # Внутренний секрет в тестах не нужен: legacy-авторизация по id открыта.
    monkeypatch.setattr(api_client, "_internal_headers", lambda: {})
    try:
        yield client
    finally:
        app.dependency_overrides.clear()
        api_client._client = previous
        await client.aclose()


def build_bot(vk: FakeVk) -> VkBot:
    return VkBot(
        api=vk,
        fsm=Fsm(),
        profiles=ProfileSync(vk),
        vk_app_id=VK_APP_ID,
        group_id=555,
    )


def user_message(text: str, user_id: int = VK_USER) -> VkMessage:
    return VkMessage(
        user_id=user_id,
        peer_id=user_id,
        text=text,
        message_id=1,
    )


def user_callback(command: str, user_id: int = VK_USER, payload=None) -> VkCallback:
    return VkCallback(
        user_id=user_id,
        peer_id=user_id,
        event_id="ev-1",
        payload={"command": command, **(payload or {})},
        conversation_message_id=33,
    )


@pytest.mark.anyio
async def test_new_vk_user_start_registers_and_shows_onboarding(
    session_factory, monkeypatch
):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await bot.handle_message(user_message("/start"))

        # Профиль синхронизирован: first_name/screen_name из VK.
        profile = await client.get(
            "/groups/me", params={"vk_user_id": VK_USER}
        )
        assert profile.status_code == 404

        me = await client.patch(
            "/users/me",
            params={"vk_user_id": VK_USER},
            json={"first_name": "Ваня", "username": "vanya"},
        )
        assert me.status_code == 200
        assert me.json()["first_name"] == "Ваня"

    onboarding = vk.sent[0]
    assert "нет группы" in onboarding["text"]
    assert onboarding["keyboard"]["inline"] is True
    assert vk.answers == []


@pytest.mark.anyio
async def test_vk_user_joins_telegram_group_by_code(session_factory, monkeypatch):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups",
            json={"telegram_user_id": TG_USER, "full_name": "Староста", "name": "11А"},
        )
        assert created.status_code == 200
        code = created.json()["invite_code"]

        await bot.handle_message(user_message(f"/join {code.lower()}"))

        members = await client.get(
            "/groups/members", params={"vk_user_id": VK_USER}
        )
        assert members.status_code == 200
        member_ids = {item.get("vk_user_id") for item in members.json()}
        assert VK_USER in member_ids

    card = vk.sent[-2]
    assert "11А" in card["text"]
    assert code in card["text"]
    assert "Ваня (@vanya)" in card["text"]


@pytest.mark.anyio
async def test_vk_create_group_flow_and_qr(session_factory, monkeypatch):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await bot.handle_message(user_message("/start"))
        await bot.handle_callback(user_callback("onboarding:create"))
        await bot.handle_message(user_message("11Б"))

        status = await client.get(
            "/groups/me", params={"vk_user_id": VK_USER}
        )
        assert status.status_code == 200
        assert status.json()["name"] == "11Б"
        code = status.json()["invite_code"]

        await bot.handle_callback(user_callback("group:qr"))

    assert len(vk.uploads) == 1
    assert vk.uploads[0].startswith(b"\x89PNG")
    qr_message = vk.sent[-1]
    assert qr_message["attachment"] == "photo1_2"
    assert f"https://vk.com/app{VK_APP_ID}#join_{code}" in qr_message["text"]
    assert vk.answers[-1]["event_data"] is None


@pytest.mark.anyio
async def test_vk_owner_manages_policy_and_member_rights(
    session_factory, monkeypatch
):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"vk_user_id": VK_USER, "name": "11В"}
        )
        assert created.status_code == 200
        code = created.json()["invite_code"]
        joined = await client.post(
            "/groups/join",
            json={"telegram_user_id": TG_USER, "invite_code": code},
        )
        assert joined.status_code == 200

        await bot.handle_callback(
            user_callback("settings:policy", payload={"policy": "everyone"})
        )
        await bot.handle_callback(
            user_callback(
                "settings:perm",
                payload={"platform": "tg", "user_id": TG_USER, "can_post": True},
            )
        )

        await bot.handle_callback(user_callback("group:regen"))
        new_code = (
            await client.get("/groups/me", params={"vk_user_id": VK_USER})
        ).json()["invite_code"]
        old_code_join = await client.post(
            "/groups/join",
            json={"vk_user_id": 8202, "invite_code": code},
        )

        status = (
            await client.get("/groups/me", params={"vk_user_id": VK_USER})
        ).json()
        members = (
            await client.get(
                "/groups/members", params={"vk_user_id": VK_USER}
            )
        ).json()

    assert status["posting_policy"] == "everyone"
    target = next(m for m in members if m["telegram_user_id"] == TG_USER)
    assert target["can_post"] is True
    assert new_code != code
    assert old_code_join.status_code == 404
    assert vk.answers[-1]["event_data"]["text"] == "Код приглашения обновлён"


@pytest.mark.anyio
async def test_non_owner_cannot_regenerate_invite_code(
    session_factory, monkeypatch
):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"vk_user_id": VK_USER, "name": "11Е"}
        )
        code = created.json()["invite_code"]
        joined = await client.post(
            "/groups/join",
            json={"vk_user_id": 8202, "invite_code": code},
        )
        assert joined.status_code == 200

        await bot.handle_callback(user_callback("group:regen", user_id=8202))

        current = (
            await client.get("/groups/me", params={"vk_user_id": VK_USER})
        ).json()["invite_code"]

    assert current == code
    assert vk.answers[-1]["event_data"]["type"] == "show_snackbar"
    assert "владельцу" in vk.answers[-1]["event_data"]["text"]


@pytest.mark.anyio
async def test_vk_user_leaves_group_after_confirmation(session_factory, monkeypatch):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"vk_user_id": VK_USER, "name": "11Г"}
        )
        assert created.status_code == 200

        await bot.handle_callback(user_callback("group:leave"))
        await bot.handle_callback(user_callback("leave:confirm"))

        assert (
            await client.get("/groups/me", params={"vk_user_id": VK_USER})
        ).status_code == 404

    assert vk.sent[-1]["keyboard"]["buttons"] == []
    assert "Вы вышли из группы" in vk.edits[-1]["text"]


@pytest.mark.anyio
async def test_telegram_group_can_see_vk_member(session_factory, monkeypatch):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"telegram_user_id": TG_USER, "name": "11Д"}
        )
        code = created.json()["invite_code"]
        await bot.handle_message(user_message(f"/join {code}"))

        members = await client.get(
            "/groups/members", params={"telegram_user_id": TG_USER}
        )

    assert members.status_code == 200
    names = [item.get("first_name") for item in members.json()]
    assert "Ваня" in names
