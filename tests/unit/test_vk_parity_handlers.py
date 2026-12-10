"""Юнит-тесты разделов «Расписание» и «Уведомления» VK-бота (Шаг 27.4).

Бэкенд подменяется функциями `bot.api_client`, VK API — заглушкой. Сценарии
идут через настоящий диспетчер, чтобы проверить маршрутизацию callback и
FSM-состояний.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from bot import api_client
from vk_bot.fsm import Fsm
from vk_bot.handlers import dispatch_callback, dispatch_message
from vk_bot.handlers import notifications as notifications_module
from vk_bot.handlers import schedule as schedule_module
from vk_bot.longpoll import VkCallback, VkMessage

USER = 100
STATUS = {
    "id": 1,
    "name": "11А",
    "is_owner": True,
    "can_post": True,
    "schedule_mode": "weekly",
    "current_week_parity": None,
    "has_group_schedule": True,
    "has_personal_schedule": False,
}


class FakeApi:
    def __init__(self) -> None:
        self.downloaded: list[str] = []
        self.documents: list[bytes] = []
        self.photos: list[bytes] = []

    async def download_bytes(self, url: str) -> bytes:
        self.downloaded.append(url)
        return b"file-bytes"

    async def upload_photo(self, data, **kwargs):
        self.photos.append(data)
        return "photo1_2"

    async def upload_document(self, data, **kwargs):
        self.documents.append(data)
        return "doc1_2"


class FakeBot:
    def __init__(self) -> None:
        self.api = FakeApi()
        self.fsm = Fsm()
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.menus: list[str] = []
        self.vk_app_id = None

    async def send(self, peer_id, text, keyboard=None, attachment=None):
        self.sent.append(
            {"peer_id": peer_id, "text": text, "keyboard": keyboard, "attachment": attachment}
        )

    async def edit(self, callback, text, keyboard=None):
        self.edits.append({"peer_id": callback.peer_id, "text": text, "keyboard": keyboard})

    async def send_main_menu(self, peer_id, text):
        self.menus.append(text)


def message(text: str = "", raw: dict | None = None) -> VkMessage:
    return VkMessage(
        user_id=USER,
        peer_id=USER,
        text=text,
        message_id=1,
        raw=raw or {},
    )


def callback(command: str, payload: dict | None = None) -> VkCallback:
    return VkCallback(
        user_id=USER,
        peer_id=USER,
        event_id="ev-1",
        payload={"command": command, **(payload or {})},
        conversation_message_id=33,
    )


def _commands(markup: dict | None) -> list[str]:
    if not markup:
        return []
    return [
        json.loads(button["action"]["payload"])["command"]
        for row in markup["buttons"]
        for button in row
    ]


@pytest.fixture
def fake_bot() -> FakeBot:
    return FakeBot()


@pytest.fixture
def schedule_backend(monkeypatch):
    calls: dict = {
        "list_schedule": [],
        "get_my_group": [],
        "draft_schedule": [],
        "bulk_save_schedule": [],
    }
    state: dict = {
        "entries": [
            {
                "id": 1,
                "weekday": date.today().weekday(),
                "subject": "Физика",
                "lesson_number": 2,
                "lesson_time": "10:00",
                "room": "204",
                "teacher": "Иванов",
                "week_type": "every",
            }
        ],
        "status": dict(STATUS),
        "draft": {
            "slots": [{"weekday": 1, "subject": "Химия", "week_type": "every"}],
            "new_subjects": ["Химия"],
        },
    }

    async def list_schedule(user_id, scope="effective", *, platform="telegram"):
        calls["list_schedule"].append((user_id, scope, platform))
        return list(state["entries"])

    async def get_my_group(user_id, *, platform="telegram"):
        calls["get_my_group"].append((user_id, platform))
        return state["status"]

    async def list_homework(
        user_id, include_archived=False, sort_by=None, scope=None, *, platform="telegram"
    ):
        return []

    async def draft_schedule(user_id, scope="group", **kwargs):
        calls["draft_schedule"].append((user_id, scope, kwargs))
        return state["draft"]

    async def bulk_save_schedule(user_id, slots, *, scope="group", replace=False, platform="telegram"):
        calls["bulk_save_schedule"].append((user_id, slots, scope, replace, platform))
        return slots

    for name, func in {
        "list_schedule": list_schedule,
        "get_my_group": get_my_group,
        "list_homework": list_homework,
        "draft_schedule": draft_schedule,
        "bulk_save_schedule": bulk_save_schedule,
    }.items():
        monkeypatch.setattr(api_client, name, func)

    return calls, state


@pytest.mark.anyio
async def test_schedule_screen_shows_day_subjects(fake_bot, schedule_backend):
    calls, state = schedule_backend

    await dispatch_message(fake_bot, message("/schedule"))

    # Явная область по умолчанию — общая, если она настроена.
    assert calls["list_schedule"][-1] == (USER, "group", "vk")
    text = fake_bot.sent[-1]["text"]
    assert "Физика" in text
    assert "Показываю: 👥 Общее" in text
    # Текст дня как в TG: только предметы, без времени/кабинета/преподавателя.
    assert "10:00" not in text
    assert "каб. 204" not in text
    assert "Иванов" not in text
    assert "sched:view" in _commands(fake_bot.sent[-1]["keyboard"])


@pytest.mark.anyio
async def test_schedule_legacy_scope_button_honors_personal_and_week_alias(
    fake_bot, schedule_backend
):
    calls, state = schedule_backend
    # Личное расписание настроено — вкладка показывает именно его.
    state["status"] = {**STATUS, "has_personal_schedule": True}

    await dispatch_callback(
        fake_bot, callback("sched:scope", {"view": "week", "scope": "personal"})
    )

    assert calls["list_schedule"][-1] == (USER, "personal", "vk")
    text = fake_bot.edits[-1]["text"]
    assert "Показываю: 👤 Личное" in text
    # Старый payload `week` остаётся алиасом «Эта неделя».
    assert "Эта неделя" in text


@pytest.mark.anyio
async def test_schedule_import_collects_file_text_and_saves(
    fake_bot, schedule_backend
):
    calls, state = schedule_backend

    await dispatch_callback(fake_bot, callback("sched:import"))
    assert any(
        payload.get("scope") in ("group", "personal")
        for payload in [
            json.loads(button["action"]["payload"])
            for row in fake_bot.edits[-1]["keyboard"]["buttons"]
            for button in row
        ]
    )

    await dispatch_callback(
        fake_bot, callback("sched:import_scope", {"scope": "group"})
    )
    assert fake_bot.fsm.get_state(USER) == schedule_module.STATE_IMPORT_FILES

    doc_message = message(
        raw={
            "attachments": [
                {
                    "type": "doc",
                    "doc": {
                        "id": 7,
                        "title": "schedule",
                        "ext": "pdf",
                        "url": "https://vk/doc",
                        "size": 10,
                    },
                }
            ]
        }
    )
    await dispatch_message(fake_bot, doc_message)
    assert fake_bot.api.downloaded == ["https://vk/doc"]

    await dispatch_message(fake_bot, message("Понедельник: физика"))
    assert "Химия" in fake_bot.sent[-1]["text"]
    assert calls["draft_schedule"]
    assert calls["draft_schedule"][-1][2]["files"]

    result = await dispatch_callback(fake_bot, callback("sched:recognize"))
    assert result is None
    user_id, scope, kwargs = calls["draft_schedule"][-1]
    assert (user_id, scope) == (USER, "group")
    assert kwargs["files"] and kwargs["raw_text"] == "Понедельник: физика"
    assert "Химия" in fake_bot.edits[-1]["text"]

    result = await dispatch_callback(
        fake_bot, callback("sched:confirm", {"mode": "replace"})
    )

    assert result["type"] == "show_snackbar"
    assert calls["bulk_save_schedule"][-1] == (
        USER,
        state["draft"]["slots"],
        "group",
        True,
        "vk",
    )
    assert fake_bot.fsm.get_state(USER) is None


@pytest.mark.anyio
async def test_schedule_import_requires_source(fake_bot, schedule_backend):
    calls, _ = schedule_backend

    await dispatch_callback(fake_bot, callback("sched:import_scope", {"scope": "personal"}))
    result = await dispatch_callback(fake_bot, callback("sched:recognize"))

    assert result["type"] == "show_snackbar"
    assert calls["draft_schedule"] == []


@pytest.mark.anyio
async def test_non_owner_cannot_import_group_schedule(fake_bot, schedule_backend):
    _, state = schedule_backend
    state["status"] = {**STATUS, "is_owner": False, "can_post": False}

    await dispatch_callback(fake_bot, callback("sched:import"))
    await dispatch_callback(
        fake_bot, callback("sched:import_scope", {"scope": "group"})
    )

    assert fake_bot.fsm.get_state(USER) is None
    assert "только владелец" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_vk_schedule_mode_menu_and_clear_confirmation(
    fake_bot, schedule_backend
):
    _, state = schedule_backend
    state["status"] = {
        **STATUS,
        "schedule_mode": "biweekly",
        "current_week_parity": "even",
        "has_personal_schedule": True,
    }

    await dispatch_callback(
        fake_bot, callback("sched:cfg_scope", {"scope": "group"})
    )
    commands = _commands(fake_bot.edits[-1]["keyboard"])
    assert "sched:mode_open" in commands
    assert "Текущая неделя: чётная (" in fake_bot.edits[-1]["text"]

    await dispatch_callback(fake_bot, callback("sched:mode_open"))
    commands = _commands(fake_bot.edits[-1]["keyboard"])
    assert commands == ["sched:mode", "sched:mode", "sched:mode_cancel"]
    assert "Режим недели" in fake_bot.edits[-1]["text"]

    await dispatch_callback(fake_bot, callback("sched:mode_cancel"))
    assert "sched:mode_open" in _commands(fake_bot.edits[-1]["keyboard"])

    await dispatch_callback(
        fake_bot, callback("sched:cfg_scope", {"scope": "personal"})
    )
    assert "sched:clear" in _commands(fake_bot.edits[-1]["keyboard"])

    await dispatch_callback(fake_bot, callback("sched:clear"))
    assert fake_bot.edits[-1]["text"] == (
        "Сбросить личное расписание? Снова будет действовать общее."
    )
    assert _commands(fake_bot.edits[-1]["keyboard"]) == [
        "sched:clear_ok",
        "sched:clear_cancel",
    ]

    result = await dispatch_callback(fake_bot, callback("sched:clear_cancel"))
    assert result is None
    assert "sched:clear" in _commands(fake_bot.edits[-1]["keyboard"])


@pytest.mark.anyio
async def test_vk_schedule_clear_confirm_calls_backend(
    fake_bot, schedule_backend, monkeypatch
):
    _, state = schedule_backend
    state["status"] = {**STATUS, "has_personal_schedule": True}
    calls: list[int] = []

    async def fake_clear(user_id, *, platform="telegram"):
        calls.append(user_id)
        state["status"] = {**STATUS, "has_personal_schedule": False}
        return {"deleted_count": 1}

    monkeypatch.setattr(api_client, "clear_personal_schedule", fake_clear)

    await dispatch_callback(fake_bot, callback("sched:clear"))
    result = await dispatch_callback(fake_bot, callback("sched:clear_ok"))

    assert calls == [USER]
    assert result == {"type": "show_snackbar", "text": "Личное расписание сброшено"}
    assert "sched:copy" in _commands(fake_bot.edits[-1]["keyboard"])


@pytest.mark.anyio
async def test_vk_schedule_mode_error_stays_in_manage(
    fake_bot, schedule_backend, monkeypatch
):
    async def fake_mode(*args, **kwargs):
        from bot.api_client import ApiError

        raise ApiError(500, "backend down")

    monkeypatch.setattr(api_client, "set_schedule_mode", fake_mode)

    result = await dispatch_callback(
        fake_bot, callback("sched:mode", {"mode": "weekly"})
    )

    assert result["type"] == "show_snackbar"
    assert result["text"] == "Сервис временно недоступен, попробуйте через минуту."
    assert "sched:mode_open" in _commands(fake_bot.edits[-1]["keyboard"])


@pytest.fixture
def notifications_backend(monkeypatch):
    calls: dict = {"get": [], "update": []}
    state = {
        "settings": {
            "enabled": True,
            "notify_time": "19:00",
            "days_before": [1],
            "include_overdue": True,
            "timezone_offset_minutes": 180,
            "timezone_is_manual": False,
        }
    }

    async def get_notification_settings(user_id, *, platform="telegram"):
        calls["get"].append((user_id, platform))
        return dict(state["settings"])

    async def update_notification_settings(user_id, fields, *, platform="telegram"):
        calls["update"].append((user_id, fields, platform))
        state["settings"].update(fields)
        return dict(state["settings"])

    monkeypatch.setattr(
        api_client, "get_notification_settings", get_notification_settings
    )
    monkeypatch.setattr(
        api_client, "update_notification_settings", update_notification_settings
    )
    return calls, state


@pytest.mark.anyio
async def test_notifications_screen_shows_settings(fake_bot, notifications_backend):
    await dispatch_message(fake_bot, message("/notifications"))

    text = fake_bot.sent[-1]["text"]
    assert "19:00" in text
    assert "UTC+3 (МСК)" in text
    assert "notif:toggle" in _commands(fake_bot.sent[-1]["keyboard"])


@pytest.mark.anyio
async def test_notifications_toggle_and_day_button(
    fake_bot, notifications_backend
):
    calls, _ = notifications_backend

    await dispatch_callback(fake_bot, callback("notif:toggle"))
    assert calls["update"][-1] == (USER, {"enabled": False}, "vk")

    await dispatch_callback(fake_bot, callback("notif:day", {"day": 2}))
    assert calls["update"][-1] == (USER, {"days_before": [1, 2]}, "vk")

    await dispatch_callback(fake_bot, callback("notif:day", {"day": 1}))
    assert calls["update"][-1] == (USER, {"days_before": [2]}, "vk")


@pytest.mark.anyio
async def test_notifications_time_preset_and_custom(
    fake_bot, notifications_backend
):
    calls, _ = notifications_backend

    await dispatch_callback(
        fake_bot, callback("notif:time_set", {"time": "08:00"})
    )
    assert calls["update"][-1] == (USER, {"notify_time": "08:00"}, "vk")

    await dispatch_callback(fake_bot, callback("notif:time_custom"))
    assert fake_bot.fsm.get_state(USER) == notifications_module.STATE_TIME_INPUT

    await dispatch_message(fake_bot, message("25:99"))
    assert "формат" in fake_bot.sent[-1]["text"].casefold()
    assert fake_bot.fsm.get_state(USER) == notifications_module.STATE_TIME_INPUT

    await dispatch_message(fake_bot, message("7:05"))
    assert calls["update"][-1] == (USER, {"notify_time": "07:05"}, "vk")
    assert fake_bot.fsm.get_state(USER) is None


@pytest.mark.anyio
async def test_notifications_timezone_button(fake_bot, notifications_backend):
    calls, _ = notifications_backend

    await dispatch_callback(
        fake_bot, callback("notif:tz_set", {"minutes": 300})
    )

    assert calls["update"][-1] == (USER, {"timezone_offset_minutes": 300}, "vk")
