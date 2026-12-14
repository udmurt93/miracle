"""Тесты уведомлений бота: форматирование, планировщик и экран настроек.

Сеть не используется: `api_client` подменяется заглушками, Telegram-сессия —
`FakeSession` из conftest, поэтому проверки идут строго офлайн.
"""

from __future__ import annotations

import asyncio

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import SendMessage

from bot import api_client
from bot.formatting import (
    NOTIFICATION_DIGEST_HEADER,
    NOTIFICATION_DIGEST_TRUNCATED_TEXT,
    TEXT_EXPECTED_HINT,
    TEXT_LIMIT,
    format_group_screen,
    format_notification_digest,
    format_notification_settings,
    format_timezone_label,
)
from bot.handlers.notifications import (
    LEAD_DAYS_INVALID_TEXT,
    TIME_INVALID_TEXT,
    parse_lead_days_input,
    parse_time_input,
)
from bot.scheduler import (
    process_due_notifications_once,
    run_notification_scheduler,
)
from bot.states import NotificationStates
from tests.unit.conftest import feed_callback, feed_message, photo_sizes

# --- Форматирование: часовой пояс ---


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (180, "UTC+3 (МСК)"),
        (240, "UTC+4"),
        (0, "UTC+0"),
        (330, "UTC+5:30"),
        (-180, "UTC-3"),
        (720, "UTC+12"),
    ],
)
def test_format_timezone_label(offset: int, expected: str) -> None:
    assert format_timezone_label(offset) == expected


# --- Форматирование: сводка ---


def _notif_item(
    item_id: int,
    subject: str | None,
    description: str,
    *,
    deadline: str = "2026-12-04",
    is_personal: bool = False,
    attachments_count: int = 0,
) -> dict:
    return {
        "id": item_id,
        "subject": subject,
        "description": description,
        "deadline": deadline,
        "is_personal": is_personal,
        "attachments_count": attachments_count,
    }


def _bucket(days_before: int, target_date: str, items: list[dict]) -> dict:
    return {
        "days_before": days_before,
        "target_date": target_date,
        "items": items,
    }


def test_format_notification_digest_sections_and_marks() -> None:
    due = {
        "user_id": 1,
        "telegram_user_id": 555,
        "local_date": "2026-12-04",
        "timezone_offset_minutes": 180,
        "overdue": [
            _notif_item(
                10,
                "Математика",
                "Доделать номер 5",
                deadline="2026-12-01",
                is_personal=True,
                attachments_count=2,
            )
        ],
        "upcoming": [
            _bucket(0, "2026-12-04", [_notif_item(1, "Физика", "Параграф 3")]),
            _bucket(1, "2026-12-05", [_notif_item(2, "История", "Конспект")]),
            _bucket(3, "2026-12-07", [_notif_item(3, None, "Эссе")]),
            _bucket(7, "2026-12-11", [_notif_item(4, "Химия", "Задачи")]),
        ],
    }

    text = format_notification_digest(due)

    assert NOTIFICATION_DIGEST_HEADER in text
    assert "🔴 <b>Просрочено:</b>" in text
    assert "🔥 <b>На сегодня (04.12):</b>" in text
    assert "📅 <b>На завтра (05.12):</b>" in text
    assert "📆 <b>Через 3 дня (07.12):</b>" in text
    assert "🗓 <b>Через неделю (11.12):</b>" in text
    assert "<b>Математика</b>" in text
    # Просроченное задание показывает дату срока.
    assert "(срок 01.12)" in text
    # Личное задание — замок, вложения — счётчик.
    assert "🔒" in text
    assert "📎2" in text
    # Задание без предмета показывается описанием, а не теряется.
    assert "Эссе" in text


def test_format_notification_digest_escapes_html() -> None:
    due = {
        "overdue": [],
        "upcoming": [
            _bucket(
                1,
                "2026-12-05",
                [_notif_item(1, "A<b>B", "<script>alert(1)</script> & co")],
            )
        ],
    }

    text = format_notification_digest(due)

    assert "<script>" not in text
    assert "&lt;script&gt;" in text
    assert "A&lt;b&gt;B" not in text
    assert "AB" in text
    assert "&amp; co" in text


def test_format_notification_digest_fits_telegram_limit() -> None:
    items = [
        _notif_item(i, f"Предмет {i}", "Очень длинное описание " * 20)
        for i in range(200)
    ]
    due = {"overdue": [], "upcoming": [_bucket(1, "2026-12-05", items)]}

    text = format_notification_digest(due)

    assert len(text) <= TEXT_LIMIT
    assert NOTIFICATION_DIGEST_TRUNCATED_TEXT in text
    assert NOTIFICATION_DIGEST_HEADER in text


def test_format_notification_digest_without_items() -> None:
    text = format_notification_digest({"overdue": [], "upcoming": []})

    assert NOTIFICATION_DIGEST_HEADER in text
    assert "Актуальных заданий нет." in text


# --- Форматирование: экран настроек ---


def _settings(**overrides) -> dict:
    data = {
        "enabled": True,
        "notify_time": "19:00",
        "lead_days": 1,
        "include_overdue": True,
        "timezone_offset_minutes": 180,
        "timezone_is_manual": False,
    }
    data.update(overrides)
    return data


def test_format_notification_settings_shows_all_fields() -> None:
    text = format_notification_settings(_settings())

    assert "✅ Включены" in text
    assert "⏰ 19:00" in text
    assert "каждый день за 1 день до сдачи" in text
    assert "UTC+3 (МСК)" in text
    assert "(авто)" in text


def test_format_notification_settings_disabled_manual_and_zero_days() -> None:
    text = format_notification_settings(
        _settings(
            enabled=False,
            include_overdue=False,
            lead_days=0,
            timezone_offset_minutes=240,
            timezone_is_manual=True,
        )
    )

    assert "🔕 Выключены" in text
    assert "❌ Скрыты" in text
    assert "каждый день в день сдачи" in text
    assert "UTC+4" in text
    assert "(вручную)" in text


@pytest.mark.parametrize(
    ("days", "expected"),
    [(0, "в день сдачи"), (1, "за 1 день"), (3, "за 3 дня"), (7, "за 7 дней")],
)
def test_format_notification_settings_lead_days_plural(
    days: int, expected: str
) -> None:
    text = format_notification_settings(_settings(lead_days=days))

    assert expected in text


# --- Планировщик ---


class FakeBot:
    """Заглушка бота: пишет отправки и умеет падать по chat_id."""

    def __init__(self, errors: dict[int, Exception] | None = None) -> None:
        self.errors = errors or {}
        self.sent: list[dict] = []

    async def send_message(self, **kwargs):
        chat_id = kwargs["chat_id"]
        error = self.errors.get(chat_id)
        if error is not None:
            raise error
        self.sent.append(kwargs)
        return None


class FakeApi:
    """Заглушка API: готовый список сводок и журнал отметок."""

    def __init__(self, due_list: list[dict] | None = None) -> None:
        self.due_list = due_list or []
        self.marked: list[tuple[int, str]] = []
        self.due_calls = 0

    async def get_due_notifications(self) -> list[dict]:
        self.due_calls += 1
        return self.due_list

    async def mark_notification_sent(self, user_id: int, local_date: str) -> bool:
        self.marked.append((user_id, local_date))
        return True


def _due(user_id: int, telegram_user_id: int) -> dict:
    return {
        "user_id": user_id,
        "telegram_user_id": telegram_user_id,
        "local_date": "2026-12-04",
        "timezone_offset_minutes": 180,
        "overdue": [],
        "upcoming": [
            _bucket(1, "2026-12-05", [_notif_item(1, "Физика", "Параграф 3")])
        ],
    }


def _forbidden() -> TelegramForbiddenError:
    return TelegramForbiddenError(
        method=SendMessage(chat_id=1, text="x"), message="Forbidden: bot was blocked"
    )


def _temporary_error() -> TelegramBadRequest:
    return TelegramBadRequest(
        method=SendMessage(chat_id=1, text="x"), message="Bad Request: timeout"
    )


@pytest.mark.anyio
async def test_process_due_notifications_sends_and_marks() -> None:
    bot = FakeBot()
    api = FakeApi([_due(1, 555), _due(2, 666)])

    sent = await process_due_notifications_once(bot, api)

    assert sent == 2
    assert [message["chat_id"] for message in bot.sent] == [555, 666]
    assert api.marked == [(1, "2026-12-04"), (2, "2026-12-04")]
    first = bot.sent[0]
    assert first["parse_mode"] == "HTML"
    assert "Напоминание о заданиях" in first["text"]
    callbacks = [
        button.callback_data
        for row in first["reply_markup"].inline_keyboard
        for button in row
    ]
    assert callbacks == ["notif:open_list"]


@pytest.mark.anyio
async def test_process_due_notifications_forbidden_marks_and_continues() -> None:
    bot = FakeBot({555: _forbidden()})
    api = FakeApi([_due(1, 555), _due(2, 666)])

    sent = await process_due_notifications_once(bot, api)

    # Заблокировавший бота помечается, чтобы не долбить его каждую минуту.
    assert (1, "2026-12-04") in api.marked
    # Следующий пользователь всё равно получил сводку.
    assert [message["chat_id"] for message in bot.sent] == [666]
    assert sent == 1


@pytest.mark.anyio
async def test_process_due_notifications_temporary_error_not_marked() -> None:
    bot = FakeBot({555: _temporary_error()})
    api = FakeApi([_due(1, 555), _due(2, 666)])

    sent = await process_due_notifications_once(bot, api)

    # Временная ошибка — повторим на следующем тике, отметки нет.
    assert api.marked == [(2, "2026-12-04")]
    assert [message["chat_id"] for message in bot.sent] == [666]
    assert sent == 1


@pytest.mark.anyio
async def test_run_scheduler_survives_errors_and_stops_on_cancel() -> None:
    class FailingApi(FakeApi):
        async def get_due_notifications(self) -> list[dict]:
            self.due_calls += 1
            raise RuntimeError("backend is down")

    api = FailingApi()
    task = asyncio.create_task(
        run_notification_scheduler(FakeBot(), api, interval_seconds=0.001)
    )
    await asyncio.sleep(0.02)
    # Ошибка тика не убила фоновую задачу: она продолжает опрашивать бэкенд.
    assert api.due_calls >= 2
    assert not task.done()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- Хендлеры: экран настроек ---


def _patch_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    get_settings=None,
    update_settings=None,
) -> None:
    if get_settings is not None:
        monkeypatch.setattr(api_client, "get_notification_settings", get_settings)
    if update_settings is not None:
        monkeypatch.setattr(
            api_client, "update_notification_settings", update_settings
        )


def _callbacks(markup) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


@pytest.mark.anyio
async def test_notifications_command_shows_settings_screen(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(user_id: int) -> dict:
        return _settings()

    _patch_settings(monkeypatch, get_settings=fake_get)

    await feed_message(dp, bot, "/notifications", 3001)

    last = session_fake.sent[-1]
    assert "Настройки уведомлений" in last["text"]
    callbacks = _callbacks(last["reply_markup"])
    assert "notif:toggle_enabled" in callbacks
    assert "notif:toggle_overdue" in callbacks
    assert "notif:time" in callbacks
    assert "notif:lead_days" in callbacks
    assert "notif:tz" in callbacks
    assert "notif:day:0" not in callbacks


def test_group_screen_has_notifications_button_for_member() -> None:
    status = {
        "invite_code": "ABC1234",
        "invite_link": "",
        "posting_policy": "owner_only",
        "is_owner": False,
        "can_post": False,
    }
    members = [
        {
            "telegram_user_id": 3002,
            "full_name": "Иван",
            "is_owner": False,
            "can_post": False,
        }
    ]

    _, keyboard = format_group_screen(status, members, "miracle_bot")

    # Уведомления личные: кнопка доступна обычному участнику.
    assert "notif:open" in _callbacks(keyboard)


@pytest.mark.anyio
async def test_toggle_enabled_patches_and_redraws(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_get(user_id: int) -> dict:
        return _settings()

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings(enabled=False)

    _patch_settings(monkeypatch, get_settings=fake_get, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:toggle_enabled", 3001)

    assert calls == [{"enabled": False}]
    assert "Выключены" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_toggle_overdue_patches_and_redraws(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_get(user_id: int) -> dict:
        return _settings()

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings(include_overdue=False)

    _patch_settings(monkeypatch, get_settings=fake_get, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:toggle_overdue", 3001)

    assert calls == [{"include_overdue": False}]
    assert "Скрыты" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_lead_days_menu_and_custom_input(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    state = {"lead_days": 1}

    async def fake_get(user_id: int) -> dict:
        return _settings(**state)

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        state.update(fields)
        return _settings(**state)

    _patch_settings(monkeypatch, get_settings=fake_get, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:lead_days", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)
    assert await context.get_state() == NotificationStates.waiting_for_lead_days.state
    assert "За сколько дней" in session_fake.edits[-1]["text"]

    await feed_message(dp, bot, "7", 3001)

    assert calls == [{"lead_days": 7}]
    assert await context.get_state() is None
    assert "каждый день за 7 дней до сдачи" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_lead_days_invalid_input_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings()

    _patch_settings(monkeypatch, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:lead_days", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)

    await feed_message(dp, bot, "31", 3001)

    assert calls == []
    assert LEAD_DAYS_INVALID_TEXT in session_fake.sent[-1]["text"]
    assert await context.get_state() == NotificationStates.waiting_for_lead_days.state


@pytest.mark.anyio
async def test_time_menu_prompts_manual_input(
    dp, bot, session_fake, monkeypatch
) -> None:
    await feed_callback(dp, bot, "notif:time", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)

    assert "Во сколько присылать" in session_fake.edits[-1]["text"]
    assert await context.get_state() == NotificationStates.waiting_for_time.state
    callbacks = _callbacks(session_fake.edits[-1]["reply_markup"])
    assert callbacks == ["notif:open"]


@pytest.mark.anyio
async def test_custom_time_valid_input_saves_and_clears_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings(notify_time=fields["notify_time"])

    async def fake_get(user_id: int) -> dict:
        return _settings(notify_time="09:30")

    _patch_settings(
        monkeypatch, get_settings=fake_get, update_settings=fake_update
    )

    await feed_callback(dp, bot, "notif:time_custom", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)
    assert await context.get_state() == NotificationStates.waiting_for_time.state

    await feed_message(dp, bot, "9:30", 3001)

    assert calls == [{"notify_time": "09:30"}]
    assert await context.get_state() is None
    assert "Настройки уведомлений" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_custom_time_invalid_input_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings()

    _patch_settings(monkeypatch, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:time_custom", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)

    await feed_message(dp, bot, "25:00", 3001)

    assert calls == []
    assert TIME_INVALID_TEXT in session_fake.sent[-1]["text"]
    # Ошибка формата НЕ сбрасывает FSM: пользователь просто повторяет ввод.
    assert await context.get_state() == NotificationStates.waiting_for_time.state


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("19:00", "19:00"), ("9:05", "09:05"), ("7:5", None), ("24:00", None), ("x", None)],
)
def test_parse_time_input(raw: str, expected: str | None) -> None:
    assert parse_time_input(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0", 0), ("7", 7), ("30", 30), (" 12 ", 12), ("-1", None), ("31", None), ("x", None)],
)
def test_parse_lead_days_input(raw: str, expected: int | None) -> None:
    assert parse_lead_days_input(raw) == expected


@pytest.mark.anyio
async def test_timezone_menu_and_choice(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_update(user_id: int, fields: dict) -> dict:
        calls.append(fields)
        return _settings(
            timezone_offset_minutes=fields["timezone_offset_minutes"],
            timezone_is_manual=True,
        )

    _patch_settings(monkeypatch, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:tz", 3001)
    assert "Часовой пояс" in session_fake.edits[-1]["text"]
    assert "notif:set_tz:180" in _callbacks(session_fake.edits[-1]["reply_markup"])

    await feed_callback(dp, bot, "notif:set_tz:240", 3001)

    assert calls == [{"timezone_offset_minutes": 240}]
    assert "UTC+4" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_main_menu_button_resets_notification_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        return []

    monkeypatch.setattr(api_client, "list_homework", fake_list)

    await feed_callback(dp, bot, "notif:time_custom", 3001)
    context = dp.fsm.get_context(bot=bot, chat_id=3001, user_id=3001)
    assert await context.get_state() == NotificationStates.waiting_for_time.state

    await feed_message(dp, bot, "📋 Задания", 3001)

    assert await context.get_state() is None


# --- Конфиг и подключение планировщика к старту бота ---


def test_poll_interval_defaults_and_minimum() -> None:
    from pydantic import ValidationError

    from bot.config import Settings

    assert Settings().notification_poll_interval_seconds == 60
    assert Settings(notification_poll_interval_seconds=5).notification_poll_interval_seconds == 5
    with pytest.raises(ValidationError):
        Settings(notification_poll_interval_seconds=1)


@pytest.mark.anyio
async def test_start_and_stop_notification_scheduler(monkeypatch) -> None:
    from types import SimpleNamespace

    from bot import main as bot_main

    started: list[int] = []

    async def fake_run(bot, api_client, interval_seconds: int = 60) -> None:
        started.append(interval_seconds)
        await asyncio.Event().wait()

    monkeypatch.setattr(bot_main, "run_notification_scheduler", fake_run)
    monkeypatch.setattr(
        bot_main,
        "settings",
        SimpleNamespace(notification_poll_interval_seconds=7),
    )

    await bot_main.start_notification_scheduler(FakeBot())
    await asyncio.sleep(0)
    assert started == [7]
    assert bot_main._notification_task is not None

    await bot_main.stop_notification_scheduler()
    assert bot_main._notification_task is None


@pytest.mark.anyio
async def test_photo_in_waiting_for_time_asks_for_text_and_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_update(*args, **kwargs) -> dict:
        raise AssertionError("не должно уходить в бэкенд")

    _patch_settings(monkeypatch, update_settings=fake_update)

    await feed_callback(dp, bot, "notif:time_custom", 3002)
    context = dp.fsm.get_context(bot=bot, chat_id=3002, user_id=3002)

    await feed_message(
        dp, bot, None, 3002, update_id=3, photo=photo_sizes()
    )

    assert session_fake.sent[-1]["text"] == TEXT_EXPECTED_HINT
    assert await context.get_state() == NotificationStates.waiting_for_time.state
