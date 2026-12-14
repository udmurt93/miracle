"""Интеграционные сценарии VK-бота поверх реального FastAPI (Шаг 27.3).

Бэкенд — настоящий: запросы идут через `httpx.ASGITransport` в приложение с
тестовой SQLite-сессией. VK API подменён заглушкой, поэтому сценарии
(старт, создание группы, вход по коду, QR, права, выход) проверяют реальные
контракты `bot.api_client` ↔ `backend.app` для `vk_user_id`.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone

import httpx
import pytest

from backend.app.db import get_db
from backend.app.llm.schemas import ParsedHomework, ParsedSchedule, ParsedScheduleSlot
from backend.app.main import app
from backend.app.routers import homework as homework_router
from backend.app.routers import schedule as schedule_router
from bot import api_client
from vk_bot.bot import VkBot
from vk_bot.fsm import Fsm
from vk_bot.handlers import schedule as schedule_handler
from vk_bot.longpoll import VkCallback, VkMessage
from vk_bot.profiles import ProfileSync
from vk_bot.scheduler import process_due_notifications_once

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
        self.documents: list[bytes] = []
        self.downloaded: list[str] = []
        # Что отдаёт download_bytes: тест подменяет на настоящий PNG/PDF.
        self.download_payload: bytes = b"file-bytes"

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

    async def upload_document(self, file_bytes, **kwargs):
        self.documents.append(file_bytes)
        return "doc1_2"

    async def download_bytes(self, url: str) -> bytes:
        self.downloaded.append(url)
        return self.download_payload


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


def user_message(text: str, user_id: int = VK_USER, raw: dict | None = None) -> VkMessage:
    return VkMessage(
        user_id=user_id,
        peer_id=user_id,
        text=text,
        message_id=1,
        raw=raw or {},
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
    assert card["text"].startswith("Ваша группа")
    assert code in card["text"]
    assert "Ваня (@vanya)" not in card["text"]
    assert "Ваша роль: участник" in card["text"]


@pytest.mark.anyio
async def test_vk_create_group_flow_and_qr(session_factory, monkeypatch):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await bot.handle_message(user_message("/start"))
        await bot.handle_callback(user_callback("onboarding:create"))
        await bot.handle_callback(user_callback("onboarding:create:confirm"))

        status = await client.get(
            "/groups/me", params={"vk_user_id": VK_USER}
        )
        assert status.status_code == 200
        assert status.json()["name"] is None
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


@pytest.mark.anyio
async def test_non_owner_sees_members_but_cannot_manage(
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

        await bot.handle_message(user_message("/members", user_id=8202))
        await bot.handle_callback(user_callback("group:settings", user_id=8202))

    # Состав открыт всем, а настройки — только владельцу.
    assert "Участники группы" in vk.sent[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in vk.sent[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == ["group:back"]
    answer = vk.answers[-1]["event_data"]
    assert answer["type"] == "show_snackbar"
    assert "владельцу" in answer["text"]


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

    assert "нет группы" in vk.edits[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in vk.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == ["onboarding:create", "onboarding:join"]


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

# --- Шаг 27.4: задания, расписание и уведомления ---


def _jpeg_bytes(size: tuple[int, int] = (40, 30)) -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", size, (255, 255, 255)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _photo_raw(url: str = "https://vk/photo", photo_id: int = 42) -> dict:
    return {
        "attachments": [
            {
                "type": "photo",
                "photo": {
                    "id": photo_id,
                    "sizes": [
                        {"width": 75, "height": 75, "url": f"{url}-small"},
                        {"width": 1280, "height": 720, "url": url, "file_size": 512},
                    ],
                },
            }
        ]
    }


def _doc_raw(url: str = "https://vk/doc", doc_id: int = 7) -> dict:
    return {
        "attachments": [
            {
                "type": "doc",
                "doc": {
                    "id": doc_id,
                    "title": "homework",
                    "ext": "pdf",
                    "url": url,
                    "size": 256,
                },
            }
        ]
    }


def _payloads(message: dict) -> list[dict]:
    return [
        json.loads(button["action"]["payload"])
        for row in message["keyboard"]["buttons"]
        for button in row
    ]


async def _create_vk_group(client, name: str = "11Ж") -> dict:
    response = await client.post(
        "/groups", json={"vk_user_id": VK_USER, "name": name}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.anyio
async def test_vk_homework_full_lifecycle_with_photo(session_factory, monkeypatch):
    vk = FakeVk()
    vk.download_payload = _jpeg_bytes()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await _create_vk_group(client)

        monkeypatch.setattr(
            homework_router,
            "parse_homework_text",
            lambda *args, **kwargs: ParsedHomework(
                subject="Математика",
                description="Решить №5",
                deadline=None,
                needs_clarification=False,
                clarification_question=None,
            ),
        )
        monkeypatch.setattr(
            homework_router, "check_duplicate", lambda *args, **kwargs: None
        )

        # Добавление — только свободным текстом: черновик → предпросмотр.
        await bot.handle_message(user_message("Математика: Решить №5"))
        assert "Решить №5" in vk.sent[-1]["text"]
        await bot.handle_message(user_message("", raw=_photo_raw()))
        await bot.handle_callback(user_callback("hw:draft_confirm"))

        items = (
            await client.get("/homework", params={"vk_user_id": VK_USER})
        ).json()
        assert len(items) == 1
        item = items[0]
        item_id = item["id"]
        assert item["description"] == "Решить №5"
        assert item["subject"] == "Математика"
        assert len(item["attachments"]) == 1
        assert item["attachments"][0]["file_type"] == "photo"

        # Список: карточка открывается из кнопки задания.
        await bot.handle_message(user_message("/list"))
        card = next(
            payload
            for payload in _payloads(vk.sent[-1])
            if payload["command"] == "hw:card"
        )
        assert card["id"] == item_id

        await bot.handle_callback(user_callback("hw:card", payload=card))
        assert "Решить №5" in vk.edits[-1]["text"]
        assert "Математика" in vk.edits[-1]["text"]

        # Скачивание вложения из бэкенда и загрузка обратно в VK как фото.
        await bot.handle_callback(
            user_callback("hw:files", payload={"id": item_id})
        )
        assert len(vk.uploads) == 1
        assert vk.uploads[0].startswith(b"\xff\xd8\xff")
        assert vk.sent[-1]["attachment"] == "photo1_2"

        # Правка описания через FSM.
        await bot.handle_callback(
            user_callback("hw:edit", payload={"id": item_id})
        )
        await bot.handle_callback(
            user_callback("hw:edit_description", payload={"id": item_id})
        )
        await bot.handle_message(user_message("Новое описание"))
        updated = (
            await client.get(
                f"/homework/{item_id}", params={"vk_user_id": VK_USER}
            )
        ).json()
        assert updated["description"] == "Новое описание"

        # Отметка выполнения: новое поле completed одинаково для VK и TG.
        await bot.handle_callback(
            user_callback("hw:toggle", payload={"id": item_id})
        )
        assert vk.answers[-1]["event_data"]["type"] == "show_snackbar"
        completed = (
            await client.get(
                f"/homework/{item_id}", params={"vk_user_id": VK_USER}
            )
        ).json()
        assert completed["completed"] is True

        # Удаление с подтверждением.
        await bot.handle_callback(
            user_callback("hw:delete", payload={"id": item_id})
        )
        assert "Удалить задание" in vk.edits[-1]["text"]
        await bot.handle_callback(
            user_callback("hw:delete_yes", payload={"id": item_id})
        )
        deleted = await client.get(
            f"/homework/{item_id}", params={"vk_user_id": VK_USER}
        )
        assert deleted.status_code == 404


@pytest.mark.anyio
async def test_vk_member_adds_personal_homework_with_document(
    session_factory, monkeypatch
):
    vk = FakeVk()
    vk.download_payload = b"%PDF-1.4 test"
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"telegram_user_id": TG_USER, "name": "11К"}
        )
        code = created.json()["invite_code"]
        joined = await client.post(
            "/groups/join",
            json={"vk_user_id": VK_USER, "invite_code": code},
        )
        assert joined.status_code == 200

        monkeypatch.setattr(
            homework_router,
            "parse_homework_text",
            lambda *args, **kwargs: ParsedHomework(
                subject=None,
                description="Личный конспект",
                deadline=None,
                needs_clarification=False,
                clarification_question=None,
            ),
        )
        monkeypatch.setattr(
            homework_router, "check_duplicate", lambda *args, **kwargs: None
        )

        # Участник без права публикации: свободный текст сразу personal.
        await bot.handle_message(user_message("Личный конспект"))
        assert "Личное задание" in vk.sent[-1]["text"]
        await bot.handle_message(user_message("", raw=_doc_raw()))
        await bot.handle_callback(user_callback("hw:draft_confirm"))

        items = (
            await client.get("/homework", params={"vk_user_id": VK_USER})
        ).json()
        assert len(items) == 1
        assert items[0]["is_personal"] is True
        assert items[0]["subject"] is None
        assert items[0]["attachments"][0]["file_type"] == "document"

        # Документ скачивается и грузится в VK как doc, а не фото.
        await bot.handle_callback(
            user_callback("hw:files", payload={"id": items[0]["id"]})
        )
        assert vk.documents == [b"%PDF-1.4 test"]
        assert vk.uploads == []


@pytest.mark.anyio
async def test_vk_and_telegram_share_homework_and_completion(
    session_factory, monkeypatch
):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        created = await client.post(
            "/groups", json={"telegram_user_id": TG_USER, "name": "11Л"}
        )
        code = created.json()["invite_code"]
        await client.post(
            "/groups/join",
            json={"vk_user_id": VK_USER, "invite_code": code},
        )
        saved = await client.post(
            "/homework",
            json={
                "telegram_user_id": TG_USER,
                "raw_text": "Физика: параграф 12",
                "subject": "Физика",
                "description": "Параграф 12",
                "deadline": None,
                "scope": "group",
            },
        )
        assert saved.status_code == 200, saved.text
        item_id = saved.json()["id"]

        await bot.handle_message(user_message("/list"))
        assert "Параграф 12" in vk.sent[-1]["text"]

        await bot.handle_callback(
            user_callback("hw:toggle", payload={"id": item_id})
        )

        vk_view = (
            await client.get(
                f"/homework/{item_id}", params={"vk_user_id": VK_USER}
            )
        ).json()
        tg_view = (
            await client.get(
                f"/homework/{item_id}", params={"telegram_user_id": TG_USER}
            )
        ).json()

    assert vk_view["completed"] is True
    assert tg_view["completed"] is False
    # Legacy-поле содержит только Telegram id: VK не ломает контракт.
    assert vk_view["completed_by"] == tg_view["completed_by"] == []


@pytest.mark.anyio
async def test_vk_schedule_view_and_multi_file_import(session_factory, monkeypatch):
    vk = FakeVk()
    vk.download_payload = _jpeg_bytes()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await _create_vk_group(client, "11М")
        today = date.today()
        added = await api_client.add_schedule_entry(
            VK_USER,
            today.weekday(),
            "Физика",
            scope="group",
            lesson_number=2,
            lesson_time="10:00",
            room="204",
            teacher="Иванов",
            platform="vk",
        )
        assert added["subject"] == "Физика"

        await bot.handle_message(user_message("/schedule"))
        text = vk.sent[-1]["text"]
        assert "Физика" in text
        assert "Показываю: 👥 Общее" in text
        # Паритет с TG: время, кабинет и преподаватель в текст дня не выводятся.
        assert "10:00" not in text
        assert "каб. 204" not in text
        assert "Иванов" not in text

        await bot.handle_callback(user_callback("sched:import"))
        await bot.handle_callback(
            user_callback("sched:import_scope", payload={"scope": "group"})
        )

        seen: dict = {}

        def fake_parser(**kwargs):
            seen.update(kwargs)
            return ParsedSchedule(
                slots=[
                    ParsedScheduleSlot(
                        weekday=2, subject="Химия", week_type="every"
                    )
                ]
            )

        monkeypatch.setattr(
            schedule_router, "parse_schedule_sources", fake_parser
        )
        monkeypatch.setattr(schedule_handler, "IMPORT_COLLECT_DELAY", 0)

        await bot.handle_message(
            user_message("", raw=_photo_raw("https://vk/p1", 1))
        )
        await bot.handle_message(
            user_message("", raw=_photo_raw("https://vk/p2", 2))
        )
        assert len(vk.downloaded) == 2

        # Файлы распознаются сами, без кнопки «Распознать».
        for _ in range(100):
            if any("Химия" in message["text"] for message in vk.sent):
                break
            await asyncio.sleep(0.02)
        assert len(seen["images"]) == 2
        assert "Химия" in vk.sent[-1]["text"]

        await bot.handle_callback(
            user_callback("sched:confirm", payload={"mode": "append"})
        )
        entries = await api_client.list_schedule(
            VK_USER, scope="group", platform="vk"
        )
        assert any(entry["subject"] == "Химия" for entry in entries)
        # После сохранения открывается «Эта неделя» в той же области (6.6).
        assert "Эта неделя" in vk.edits[-1]["text"]
        assert "Химия" in vk.edits[-1]["text"]
        assert vk.answers[-1]["event_data"]["text"] == "Сохранено"


@pytest.mark.anyio
async def test_vk_notification_settings_and_scheduler_delivery(
    session_factory, monkeypatch
):
    vk = FakeVk()
    bot = build_bot(vk)

    async with backend_client(session_factory, monkeypatch) as client:
        await _create_vk_group(client, "11Н")

        # Экран настроек: переключение, дни, время и часовой пояс.
        await bot.handle_message(user_message("/notifications"))
        assert "Настройки уведомлений" in vk.sent[-1]["text"]

        await bot.handle_callback(user_callback("notif:toggle"))
        settings = await api_client.get_notification_settings(
            VK_USER, platform="vk"
        )
        assert settings["enabled"] is False

        await bot.handle_callback(user_callback("notif:toggle"))
        await bot.handle_callback(user_callback("notif:lead_days"))
        await bot.handle_message(user_message("5"))
        updated = await api_client.get_notification_settings(
            VK_USER, platform="vk"
        )
        assert updated["lead_days"] == 5

        await bot.handle_callback(
            user_callback("notif:time_set", payload={"time": "08:00"})
        )
        updated = await api_client.get_notification_settings(
            VK_USER, platform="vk"
        )
        assert updated["notify_time"] == "08:00"

        await bot.handle_callback(
            user_callback("notif:tz_set", payload={"minutes": 180})
        )
        updated = await api_client.get_notification_settings(
            VK_USER, platform="vk"
        )
        assert updated["timezone_offset_minutes"] == 180
        assert updated["timezone_is_manual"] is True

        # Готовим сводку на сейчас: окно в 60 минут после notify_time.
        now = datetime.now(timezone.utc)
        trigger_time = (now - timedelta(minutes=1)).strftime("%H:%M")
        await api_client.update_notification_settings(
            VK_USER,
            {
                "enabled": True,
                "notify_time": trigger_time,
                "lead_days": 1,
                "include_overdue": False,
                "timezone_offset_minutes": 0,
                "timezone_is_manual": True,
            },
            platform="vk",
        )
        deadline = now.date() + timedelta(days=1)
        await api_client.save_homework(
            VK_USER,
            "Математика: №5",
            "Математика",
            "№5",
            deadline.isoformat(),
            scope="group",
            platform="vk",
        )

        sent_before = len(vk.sent)
        delivered = await process_due_notifications_once(vk, api_client)

        assert delivered == 1
        assert len(vk.sent) == sent_before + 1
        digest = vk.sent[-1]
        assert digest["peer_id"] == VK_USER
        assert "№5" in digest["text"]
        assert "Напоминание о заданиях" in digest["text"]
        assert digest["keyboard"] is not None

        # Повторный тик не дублирует сводку: отметка сохранена на бэкенде.
        repeated = await process_due_notifications_once(vk, api_client)
        assert repeated == 0
        assert len(vk.sent) == sent_before + 1
