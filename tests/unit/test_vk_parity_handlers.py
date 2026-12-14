"""Юнит-тесты разделов «Расписание» и «Уведомления» VK-бота (Шаг 27.4).

Бэкенд подменяется функциями `bot.api_client`, VK API — заглушкой. Сценарии
идут через настоящий диспетчер, чтобы проверить маршрутизацию callback и
FSM-состояний.
"""

from __future__ import annotations

import asyncio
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
        self.group_id = None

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
    # Экран импорта сразу показывает область и кнопки ввода (6.5).
    assert fake_bot.fsm.get_state(USER) == schedule_module.STATE_IMPORT_FILES
    payloads = [
        json.loads(button["action"]["payload"])
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert any(
        payload.get("command") == "sched:import_scope"
        and payload.get("scope") in ("group", "personal")
        for payload in payloads
    )
    # Отдельной кнопки «Распознать» нет: источник распознаётся сам.
    assert not any(
        payload.get("command") == "sched:recognize" for payload in payloads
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
    user_id, scope, kwargs = calls["draft_schedule"][-1]
    assert (user_id, scope) == (USER, "group")
    assert kwargs["files"] and kwargs["raw_text"] == "Понедельник: физика"

    result = await dispatch_callback(fake_bot, callback("sched:replace"))

    assert result is None
    assert "Заменить расписание целиком?" in fake_bot.edits[-1]["text"]
    result = await dispatch_callback(fake_bot, callback("sched:replace_ok"))

    assert result["type"] == "show_snackbar"
    assert result["text"] == "Сохранено"
    assert calls["bulk_save_schedule"][-1] == (
        USER,
        state["draft"]["slots"],
        "group",
        True,
        "vk",
    )
    # После сохранения открывается «Эта неделя» в той же области (6.6).
    assert "Эта неделя" in fake_bot.edits[-1]["text"]
    assert fake_bot.fsm.get_state(USER) is None


@pytest.mark.anyio
async def test_schedule_import_file_recognized_without_button(
    fake_bot, schedule_backend, monkeypatch
):
    """Файл без текста сам уходит в LLM после паузы на дособирание."""
    calls, _ = schedule_backend
    monkeypatch.setattr(schedule_module, "IMPORT_COLLECT_DELAY", 0)

    await dispatch_callback(fake_bot, callback("sched:import"))
    await dispatch_message(
        fake_bot,
        message(
            raw={
                "attachments": [
                    {
                        "type": "photo",
                        "photo": {
                            "sizes": [
                                {
                                    "url": "https://vk/p1",
                                    "width": 800,
                                    "height": 600,
                                }
                            ]
                        },
                    }
                ]
            }
        ),
    )
    await asyncio.sleep(0.05)

    assert calls["draft_schedule"]
    assert calls["draft_schedule"][-1][2]["files"]
    assert "Химия" in fake_bot.sent[-1]["text"]


@pytest.mark.anyio
async def test_schedule_import_requires_source(fake_bot, schedule_backend):
    calls, _ = schedule_backend

    await dispatch_callback(fake_bot, callback("sched:import_scope", {"scope": "personal"}))
    commands = _commands(fake_bot.edits[-1]["keyboard"])
    assert "sched:recognize" not in commands

    await dispatch_message(fake_bot, message("   "))
    assert calls["draft_schedule"] == []


@pytest.mark.anyio
async def test_non_owner_cannot_import_group_schedule(fake_bot, schedule_backend):
    _, state = schedule_backend
    state["status"] = {**STATUS, "is_owner": False, "can_post": False}

    await dispatch_callback(fake_bot, callback("sched:import"))
    await dispatch_callback(
        fake_bot, callback("sched:import_scope", {"scope": "group"})
    )

    assert "только владельцу" in fake_bot.edits[-1]["text"]
    # Участник остаётся в личной области: общая ему недоступна (6.2).
    assert fake_bot.fsm.get_data(USER)["import_scope"] == "personal"


async def _vk_preview(fake_bot) -> None:
    """Дойти до предпросмотра импорта: вход + текст (распознаётся сразу)."""
    await dispatch_callback(fake_bot, callback("sched:import"))
    await dispatch_message(fake_bot, message("Понедельник: химия"))


@pytest.mark.anyio
async def test_schedule_import_scope_switch_resets_input(
    fake_bot, schedule_backend
):
    """Смена области на вводе сбрасывает накопленное и перерисовывает экран."""
    _, state = schedule_backend

    await dispatch_callback(fake_bot, callback("sched:import"))
    assert fake_bot.fsm.get_data(USER)["import_scope"] == "group"
    await dispatch_callback(
        fake_bot, callback("sched:import_scope", {"scope": "personal"})
    )

    data = fake_bot.fsm.get_data(USER)
    assert data["import_scope"] == "personal"
    assert data["import_files"] == []
    assert data["import_text"] is None
    assert data["import_draft"] is None
    assert fake_bot.fsm.get_state(USER) == schedule_module.STATE_IMPORT_FILES
    text = fake_bot.edits[-1]["text"]
    assert "Область импорта: 👤 Личное" in text
    assert "sched:import_scope" in _commands(fake_bot.edits[-1]["keyboard"])


@pytest.mark.anyio
async def test_schedule_import_scope_locked_on_preview(
    fake_bot, schedule_backend
):
    await _vk_preview(fake_bot)
    assert fake_bot.fsm.get_data(USER)["import_draft"]

    result = await dispatch_callback(
        fake_bot, callback("sched:import_scope", {"scope": "personal"})
    )

    assert result == {
        "type": "show_snackbar",
        "text": "Область импорта уже выбрана. Завершите импорт или отмените его.",
    }
    assert fake_bot.fsm.get_data(USER)["import_scope"] == "group"


@pytest.mark.anyio
async def test_schedule_import_scope_keyboard_owner_and_member(
    fake_bot, schedule_backend
):
    _, state = schedule_backend
    await dispatch_callback(fake_bot, callback("sched:import"))
    owner_payloads = [
        json.loads(button["action"]["payload"])
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
        if json.loads(button["action"]["payload"]).get("command")
        == "sched:import_scope"
    ]
    assert [p["scope"] for p in owner_payloads] == ["group", "personal"]

    state["status"] = {**STATUS, "is_owner": False}
    await dispatch_callback(fake_bot, callback("sched:import"))
    member_payloads = [
        json.loads(button["action"]["payload"])
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
        if json.loads(button["action"]["payload"]).get("command")
        == "sched:import_scope"
    ]
    assert [p["scope"] for p in member_payloads] == ["personal"]


@pytest.mark.anyio
async def test_schedule_import_back_and_cancel_ask_to_discard(
    fake_bot, schedule_backend
):
    calls, _ = schedule_backend
    await _vk_preview(fake_bot)

    # «Назад» с предпросмотра спрашивает, отбросить ли распознанное.
    result = await dispatch_callback(fake_bot, callback("sched:discard"))
    assert result is None
    assert fake_bot.edits[-1]["text"] == "Отбросить распознанное расписание?"
    assert _commands(fake_bot.edits[-1]["keyboard"]) == [
        "sched:discard_ok",
        "sched:discard_cancel",
    ]

    # «Отмена» возвращает к тому же предпросмотру.
    await dispatch_callback(fake_bot, callback("sched:discard_cancel"))
    assert "Распознанное расписание" in fake_bot.edits[-1]["text"]
    assert calls["bulk_save_schedule"] == []

    # «Да, отбросить» удаляет черновик и возвращает в manage.
    await dispatch_callback(fake_bot, callback("sched:discard"))
    result = await dispatch_callback(fake_bot, callback("sched:discard_ok"))
    assert result == {"type": "show_snackbar", "text": "Импорт отменён."}
    assert fake_bot.fsm.get_state(USER) is None
    assert "Общее расписание" in fake_bot.edits[-1]["text"]
    assert calls["bulk_save_schedule"] == []


@pytest.mark.anyio
async def test_schedule_import_replace_needs_confirmation(
    fake_bot, schedule_backend
):
    calls, state = schedule_backend
    await _vk_preview(fake_bot)

    result = await dispatch_callback(fake_bot, callback("sched:replace"))
    assert result is None
    assert fake_bot.edits[-1]["text"] == (
        "Заменить расписание целиком? Текущие пары будут удалены."
    )
    assert _commands(fake_bot.edits[-1]["keyboard"]) == [
        "sched:replace_ok",
        "sched:replace_cancel",
    ]
    assert calls["bulk_save_schedule"] == []

    await dispatch_callback(fake_bot, callback("sched:replace_cancel"))
    assert "Распознанное расписание" in fake_bot.edits[-1]["text"]
    assert calls["bulk_save_schedule"] == []

    await dispatch_callback(fake_bot, callback("sched:replace"))
    result = await dispatch_callback(fake_bot, callback("sched:replace_ok"))
    assert result == {"type": "show_snackbar", "text": "Сохранено"}
    assert calls["bulk_save_schedule"][-1][3] is True
    assert "Эта неделя" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_schedule_import_append_saves_and_opens_this_week(
    fake_bot, schedule_backend
):
    calls, state = schedule_backend
    await _vk_preview(fake_bot)

    result = await dispatch_callback(fake_bot, callback("sched:confirm"))

    assert result == {"type": "show_snackbar", "text": "Сохранено"}
    user_id, slots, scope, replace, platform = calls["bulk_save_schedule"][-1]
    assert (user_id, scope, replace, platform) == (USER, "group", False, "vk")
    assert slots == state["draft"]["slots"]
    assert calls["list_schedule"][-1] == (USER, "group", "vk")
    assert "Эта неделя" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_schedule_import_save_error_keeps_preview_retryable(
    fake_bot, schedule_backend, monkeypatch
):
    """Ошибка сохранения не теряет предпросмотр и не пишет частично."""
    calls, state = schedule_backend
    await _vk_preview(fake_bot)

    async def failing_save(user_id, slots, **kwargs):
        calls["bulk_save_schedule"].append((user_id, slots, "group", False, "vk"))
        raise api_client.ApiError(500, "boom")

    monkeypatch.setattr(api_client, "bulk_save_schedule", failing_save)

    result = await dispatch_callback(fake_bot, callback("sched:confirm"))

    assert result == {
        "type": "show_snackbar",
        "text": "Сервис временно недоступен, попробуйте через минуту.",
    }
    assert len(calls["bulk_save_schedule"]) == 1
    assert fake_bot.fsm.get_state(USER) == schedule_module.STATE_IMPORT_FILES
    assert fake_bot.fsm.get_data(USER)["import_draft"]["slots"]


@pytest.mark.anyio
async def test_schedule_import_stale_preview_does_not_save(
    fake_bot, schedule_backend
):
    calls, _ = schedule_backend

    # Кнопки предпросмотра без черновика в FSM — устаревшее сообщение.
    result = await dispatch_callback(fake_bot, callback("sched:confirm"))
    assert result == {
        "type": "show_snackbar",
        "text": "Этот предпросмотр устарел. Загрузите заново.",
    }
    assert calls["bulk_save_schedule"] == []

    result = await dispatch_callback(fake_bot, callback("sched:replace"))
    assert result == {
        "type": "show_snackbar",
        "text": "Этот предпросмотр устарел. Загрузите заново.",
    }
    assert calls["bulk_save_schedule"] == []


@pytest.mark.anyio
async def test_schedule_import_parse_error_writes_nothing(
    fake_bot, schedule_backend, monkeypatch
):
    """Ошибка распознавания не пишет частично и не теряет экран ввода."""
    calls, _ = schedule_backend
    await dispatch_callback(fake_bot, callback("sched:import"))

    async def failing_draft(*args, **kwargs):
        calls["draft_schedule"].append((args, kwargs))
        raise api_client.ApiError(400, "bad file")

    monkeypatch.setattr(api_client, "draft_schedule", failing_draft)

    photo_message = message(
        raw={
            "attachments": [
                {
                    "type": "photo",
                    "photo": {
                        "sizes": [
                            {
                                "url": "https://vk/p1",
                                "width": 800,
                                "height": 600,
                            }
                        ]
                    },
                }
            ]
        }
    )
    await dispatch_message(fake_bot, photo_message)
    assert fake_bot.fsm.get_data(USER)["import_files"]

    await schedule_module._flush_import_collect(fake_bot, photo_message)

    assert "Не удалось разобрать файл или текст." in fake_bot.sent[-1]["text"]
    assert calls["bulk_save_schedule"] == []
    data = fake_bot.fsm.get_data(USER)
    assert data["import_draft"] is None
    # Источник забран в запрос: следующий ввод начнёт с чистого листа.
    assert data["import_files"] == []
    assert fake_bot.fsm.get_state(USER) == schedule_module.STATE_IMPORT_FILES


@pytest.mark.anyio
async def test_schedule_import_empty_draft_saves_nothing(
    fake_bot, schedule_backend
):
    calls, state = schedule_backend
    state["draft"] = {"slots": [], "new_subjects": []}

    await _vk_preview(fake_bot)

    assert fake_bot.fsm.get_data(USER)["import_draft"] is None
    assert "Не удалось найти пары" in fake_bot.sent[-1]["text"]
    assert calls["bulk_save_schedule"] == []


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
            "lead_days": 1,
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
async def test_notifications_toggle_and_lead_days_input(
    fake_bot, notifications_backend
):
    calls, _ = notifications_backend

    await dispatch_callback(fake_bot, callback("notif:toggle"))
    assert calls["update"][-1] == (USER, {"enabled": False}, "vk")

    await dispatch_callback(fake_bot, callback("notif:lead_days"))
    assert fake_bot.fsm.get_state(USER) == (
        notifications_module.STATE_LEAD_DAYS_INPUT
    )
    assert "0 до 30" in fake_bot.edits[-1]["text"]

    await dispatch_message(fake_bot, message("7"))
    assert calls["update"][-1] == (USER, {"lead_days": 7}, "vk")
    assert fake_bot.fsm.get_state(USER) is None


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
