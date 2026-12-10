"""Тесты хендлеров расписания (bot/handlers/schedule.py) — UX 14.3а.

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` со всеми роутерами — это проверяет, что текст в
`waiting_for_subject` не уезжает в разбор ДЗ из `homework.py`.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import date, timedelta

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import WEEKDAY_NAMES
from bot.handlers import schedule as schedule_handlers
from bot.states import ScheduleStates
from tests.unit.conftest import (
    document_object,
    feed_callback,
    feed_message,
    photo_sizes,
)

TODAY = date.today()
TOMORROW = TODAY + timedelta(days=1)

GROUP_STATUS = {
    "id": 1,
    "invite_code": "ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
    "schedule_mode": "weekly",
    "current_week_parity": None,
    "has_group_schedule": True,
    "has_personal_schedule": False,
}

EMPTY_STATUS = {
    **GROUP_STATUS,
    "has_group_schedule": False,
    "has_personal_schedule": False,
}

PERSONAL_STATUS = {
    **GROUP_STATUS,
    "is_owner": False,
    "can_post": True,
    "has_personal_schedule": True,
}

BIWEEKLY_STATUS = {
    **GROUP_STATUS,
    "schedule_mode": "biweekly",
    "current_week_parity": "odd",
}

SCHEDULE = [
    {"id": 3, "weekday": TODAY.weekday(), "subject": "Математика", "week_type": "every"},
    {"id": 4, "weekday": TODAY.weekday(), "subject": "Физика", "week_type": "every"},
]

HOMEWORK = [
    {
        "id": 10,
        "subject": "Математика",
        "description": "№5",
        "deadline": TODAY.isoformat(),
        "completed_by": [],
        "attachments": [],
    }
]


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


def _buttons(markup) -> list[str]:
    return [
        button.callback_data for row in markup.inline_keyboard for button in row
    ]


async def _state(dp, bot, user_id: int):
    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    return await dp.fsm.storage.get_state(key)


async def _data(dp, bot, user_id: int) -> dict:
    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    return (await dp.fsm.storage.get_data(key)) or {}


@pytest.fixture(autouse=True)
def _clear_album_buffers():
    """Незавершённые альбомы не должны перетекать между тестами."""
    schedule_handlers._reset_album_buffers()
    yield
    schedule_handlers._reset_album_buffers()


# --- просмотр ---


@pytest.mark.anyio
async def test_schedule_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(telegram_user_id: int):
        return None

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        calls.append(telegram_user_id)
        return SCHEDULE

    _patch(monkeypatch, get_my_group=fake_status, list_schedule=fake_schedule)

    await feed_message(dp, bot, "/schedule", 3001)

    assert "Вы не в группе. Создайте её или присоединитесь по коду." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None
    # Без группы расписание даже не запрашиваем.
    assert calls == []


@pytest.mark.anyio
async def test_schedule_empty_offers_to_create_group_or_personal(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Ни общего, ни личного расписания — короткий экран без запроса слотов."""
    calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return EMPTY_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        calls.append((telegram_user_id, scope))
        return []

    _patch(monkeypatch, get_my_group=fake_status, list_schedule=fake_schedule)

    await feed_message(dp, bot, "/schedule", 1001)

    last = session_fake.sent[-1]
    assert "📅 <b>Расписание</b>" in last["text"]
    # Общего нет — открываем личную область и честно говорим, что она пуста.
    assert "Показываю: 👤 Личное" in last["text"]
    assert "Расписание не настроено." in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:this_week",
        "sched_view:next_week",
        "sched_scope:group:today",
        "sched_scope:personal:today",
        "sched_cfg:personal",
        "sched_cfg",
    ]
    assert calls == []


@pytest.mark.anyio
async def test_schedule_today_shows_pairs_with_homework(
    dp, bot, session_fake, monkeypatch
) -> None:
    scopes: list[str] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        scopes.append(scope)
        return SCHEDULE

    async def fake_list(telegram_user_id: int, include_archived: bool = False):
        assert include_archived is False
        return HOMEWORK

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
        list_homework=fake_list,
    )

    await feed_message(dp, bot, "/schedule", 1001)

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert f"📅 <b>{WEEKDAY_NAMES[TODAY.weekday()]}" in last["text"]
    assert "└ №5" in last["text"]
    assert "Показываю: 👥 Общее" in last["text"]
    # Явная область: просмотр запрашивает group или personal, не effective.
    assert scopes == ["group"]
    assert _buttons(last["reply_markup"]) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:this_week",
        "sched_view:next_week",
        "sched_scope:group:today",
        "sched_scope:personal:today",
        "sched_cfg",
    ]


@pytest.mark.anyio
async def test_schedule_tabs_switch_today_tomorrow_and_week(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [
            {
                "id": 3,
                "weekday": TOMORROW.weekday(),
                "subject": "Физика",
                "week_type": "every",
            }
        ]

    async def fake_list(telegram_user_id: int, include_archived: bool = False):
        return []

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
        list_homework=fake_list,
    )

    await feed_callback(dp, bot, "sched_view:tomorrow", 1001)
    assert f"<b>{WEEKDAY_NAMES[TOMORROW.weekday()]}" in session_fake.edits[-1]["text"]
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[0][1].text == (
        "• Завтра •"
    )

    # Старый callback `week` работает как «Эта неделя».
    await feed_callback(dp, bot, "sched_view:week", 1001)
    assert session_fake.edits[-1]["text"].startswith("📅 <b>Эта неделя")
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[1][0].text == (
        "• Эта неделя •"
    )

    await feed_callback(dp, bot, "sched_view:next_week", 1001)
    assert session_fake.edits[-1]["text"].startswith("📅 <b>Следующая неделя")
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[1][1].text == (
        "• Следующая неделя •"
    )


@pytest.mark.anyio
async def test_schedule_reports_service_unavailable_on_connect_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int):
        raise httpx.ConnectError("connection refused")

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_message(dp, bot, "/schedule", 3002)

    assert "Сервис временно недоступен" in session_fake.sent[-1]["text"]


# --- меню настройки ---


@pytest.mark.anyio
async def test_owner_settings_offer_group_and_personal(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_cfg", 1001)

    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_back",
    ]


@pytest.mark.anyio
async def test_participant_settings_open_personal_menu_directly(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "has_personal_schedule": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_cfg", 1002)

    callbacks = _buttons(session_fake.edits[-1]["reply_markup"])
    # Общего расписания участнику не предлагаем.
    assert "sched_cfg:group" not in callbacks
    assert callbacks == [
        "sched_edit:personal",
        "sched_imp:start:personal",
        "sched_clear",
        "sched_back",
    ]


@pytest.mark.anyio
async def test_group_settings_show_mode_switch(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_cfg:group", 1001)

    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:group",
        "sched_imp:start:group",
        "sched_mode",
        "sched_back",
    ]


@pytest.mark.anyio
async def test_non_owner_cannot_open_group_settings(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "has_personal_schedule": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_cfg:group", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_non_owner_cannot_open_group_edit(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "has_personal_schedule": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_edit:group", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.edits == []


# --- копирование и сброс личного расписания ---


@pytest.mark.anyio
async def test_copy_personal_schedule_redraws_menu(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(telegram_user_id: int) -> dict:
        # После копирования у участника появилось личное расписание.
        return {**GROUP_STATUS, "has_personal_schedule": True}

    async def fake_copy(telegram_user_id: int) -> list[dict]:
        calls.append(telegram_user_id)
        return SCHEDULE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        copy_personal_schedule=fake_copy,
    )

    await feed_callback(dp, bot, "sched_copy", 1001)

    assert calls == [1001]
    assert session_fake.answered[-1]["text"] == "Личное расписание создано"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:personal",
        "sched_imp:start:personal",
        "sched_clear",
        "sched_back",
    ]
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[3][0].text == (
        "🗑 Сбросить"
    )


@pytest.mark.anyio
async def test_copy_personal_schedule_400_shows_empty_group_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_copy(telegram_user_id: int) -> list[dict]:
        raise ApiError(400, "Group schedule is empty")

    _patch(monkeypatch, copy_personal_schedule=fake_copy)

    await feed_callback(dp, bot, "sched_copy", 1001)

    assert session_fake.answered[-1]["text"] == "Общее расписание пустое"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_clear_personal_schedule_requires_confirmation(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "has_personal_schedule": False}

    async def fake_clear(telegram_user_id: int) -> dict:
        calls.append(telegram_user_id)
        return {"deleted_count": 2}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        clear_personal_schedule=fake_clear,
    )

    await feed_callback(dp, bot, "sched_clear", 1001)

    # До подтверждения ничего не удаляем.
    assert calls == []
    assert session_fake.edits[-1]["text"] == (
        "Сбросить личное расписание? Снова будет действовать общее."
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_clear_ok",
        "sched_clear_cancel",
    ]

    await feed_callback(dp, bot, "sched_clear_ok", 1001)

    assert calls == [1001]
    assert session_fake.answered[-1]["text"] == "Личное расписание сброшено"
    # Личного больше нет, общее есть: предлагаем скопировать его заново.
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_copy",
        "sched_edit:personal",
        "sched_imp:start:personal",
        "sched_back",
    ]
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[1][0].text == (
        "📋 Скопировать из группы"
    )


@pytest.mark.anyio
async def test_clear_personal_schedule_cancel_returns_to_manage(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "has_personal_schedule": True}

    async def fake_clear(telegram_user_id: int) -> dict:
        calls.append(telegram_user_id)
        return {"deleted_count": 2}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        clear_personal_schedule=fake_clear,
    )

    await feed_callback(dp, bot, "sched_clear", 1001)
    await feed_callback(dp, bot, "sched_clear_cancel", 1001)

    assert calls == []
    # Вернулись в manage личной области, личное расписание на месте.
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:personal",
        "sched_imp:start:personal",
        "sched_clear",
        "sched_back",
    ]


# --- правка пар по дням ---


@pytest.mark.anyio
async def test_group_edit_day_lists_only_that_day(
    dp, bot, session_fake, monkeypatch
) -> None:
    scopes: list[str] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        scopes.append(scope)
        return [
            {"id": 3, "weekday": 2, "subject": "Математика", "week_type": "every"},
            {"id": 4, "weekday": 4, "subject": "История", "week_type": "every"},
        ]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_edit:group", 1001)
    assert _buttons(session_fake.edits[-1]["reply_markup"])[:-1] == [
        f"sched_eday:group:{index}" for index in range(7)
    ]

    await feed_callback(dp, bot, "sched_eday:group:2", 1001)

    last = session_fake.edits[-1]
    assert "• Математика" in last["text"]
    assert "История" not in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "sched_del:group:3:2",
        "sched_add:group:2",
        "sched_fill:group:2",
        "sched_cfg:group",
    ]
    assert scopes == ["group"]


@pytest.mark.anyio
async def test_personal_edit_day_uses_personal_scope(
    dp, bot, session_fake, monkeypatch
) -> None:
    scopes: list[str] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return PERSONAL_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        scopes.append(scope)
        return [
            {"id": 8, "weekday": 1, "subject": "Химия", "week_type": "every"}
        ]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_eday:personal:1", 1002)

    assert scopes == ["personal"]
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_del:personal:8:1",
        "sched_add:personal:1",
        "sched_fill:personal:1",
        "sched_cfg:personal",
    ]


@pytest.mark.anyio
async def test_add_entries_full_cycle_for_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    """«Добавить пары» → текст списком → draft(fixed_weekday) → bulk."""
    drafted: list[tuple] = []
    saved: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(
        telegram_user_id: int,
        scope: str = "group",
        *,
        raw_text=None,
        file_base64=None,
        filename=None,
        mime_type=None,
        fixed_weekday=None,
    ) -> dict:
        drafted.append((telegram_user_id, scope, raw_text, fixed_weekday))
        return {
            "slots": [
                {"weekday": 2, "subject": "Математика", "week_type": "every"},
                {"weekday": 2, "subject": "Физика", "week_type": "every"},
            ],
            "new_subjects": [],
            "schedule_mode": "weekly",
        }

    async def fake_bulk(
        telegram_user_id: int, slots: list[dict], *, scope: str = "group", replace=False
    ) -> list[dict]:
        saved.append((telegram_user_id, list(slots), scope, replace))
        return []

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [
            {"id": 5, "weekday": 2, "subject": "Математика", "week_type": "every"},
            {"id": 6, "weekday": 2, "subject": "Физика", "week_type": "every"},
        ]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_fill:group:2", 1001)
    assert "все пары на <b>Среда</b>" in session_fake.edits[-1]["text"]
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == ["sched_add:cancel"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    data = await _data(dp, bot, 1001)
    assert data["weekday"] == 2
    assert data["scope"] == "group"

    await feed_message(dp, bot, "  Математика, физика  ", 1001)

    assert drafted == [(1001, "group", "Математика, физика", 2)]
    # Предпросмотр: до подтверждения ничего не записано.
    assert saved == []
    assert "Будут добавлены пары:" in session_fake.sent[-1]["text"]
    assert _buttons(session_fake.sent[-1]["reply_markup"]) == [
        "sched_fill_ok:group:2",
        "sched_fill_cancel:group:2",
    ]

    await feed_callback(dp, bot, "sched_fill_ok:group:2", 1001)

    assert saved == [
        (
            1001,
            [
                {"weekday": 2, "subject": "Математика", "week_type": "every"},
                {"weekday": 2, "subject": "Физика", "week_type": "every"},
            ],
            "group",
            False,
        )
    ]
    sent = session_fake.edits[-1]
    assert sent["parse_mode"] == "HTML"
    assert "Среда" in sent["text"]
    assert "• Математика" in sent["text"]
    assert _buttons(sent["reply_markup"]) == [
        "sched_del:group:5:2",
        "sched_del:group:6:2",
        "sched_add:group:2",
        "sched_fill:group:2",
        "sched_cfg:group",
    ]
    # Состояние сброшено: следующий текст — снова новое ДЗ.
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_add_entries_full_cycle_for_personal(
    dp, bot, session_fake, monkeypatch
) -> None:
    drafted: list[tuple] = []
    saved: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return PERSONAL_STATUS

    async def fake_draft(
        telegram_user_id: int,
        scope: str = "group",
        *,
        raw_text=None,
        file_base64=None,
        filename=None,
        mime_type=None,
        fixed_weekday=None,
    ) -> dict:
        drafted.append((telegram_user_id, scope, raw_text, fixed_weekday))
        return {
            "slots": [{"weekday": 4, "subject": "История", "week_type": "every"}],
            "new_subjects": [],
            "schedule_mode": "weekly",
        }

    async def fake_bulk(
        telegram_user_id: int, slots: list[dict], *, scope: str = "group", replace=False
    ) -> list[dict]:
        saved.append((telegram_user_id, list(slots), scope, replace))
        return []

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{"id": 6, "weekday": 4, "subject": "История", "week_type": "every"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_fill:personal:4", 1002)
    await feed_message(dp, bot, "История", 1002)
    assert drafted == [(1002, "personal", "История", 4)]
    assert saved == []

    await feed_callback(dp, bot, "sched_fill_ok:personal:4", 1002)

    assert saved == [
        (
            1002,
            [{"weekday": 4, "subject": "История", "week_type": "every"}],
            "personal",
            False,
        )
    ]
    assert _buttons(session_fake.edits[-1]["reply_markup"])[0] == (
        "sched_del:personal:6:4"
    )


@pytest.mark.anyio
async def test_biweekly_add_asks_week_type_then_saves_single_pair(
    dp, bot, session_fake, monkeypatch
) -> None:
    """В режиме двух недель сначала явный выбор чётности, затем одна пара."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return BIWEEKLY_STATUS

    async def fake_add(
        telegram_user_id: int,
        weekday: int,
        subject: str,
        week_type: str = "every",
        scope: str = "group",
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type, scope))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{"id": 5, "weekday": 1, "subject": "Физика", "week_type": "even"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:group:1", 1002)

    text = session_fake.edits[-1]["text"]
    assert "На какой неделе проходит предмет?" in text
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_wtype:group:1:every",
        "sched_wtype:group:1:even",
        "sched_wtype:group:1:odd",
        "sched_add:cancel",
    ]
    assert await _state(dp, bot, 1002) == ScheduleStates.waiting_for_week_type.state

    await feed_callback(dp, bot, "sched_wtype:group:1:even", 1002)
    assert "чётная" in session_fake.edits[-1]["text"]

    await feed_message(dp, bot, "Физика", 1002)

    assert added == [(1002, 1, "Физика", "even", "group")]
    assert await _state(dp, bot, 1002) is None


@pytest.mark.anyio
async def test_non_owner_cannot_start_adding_to_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_add:group:2", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    # Выбор типа недели/предмета участнику не показываем.
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_delete_entry_redraws_day_edit_and_answers(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_delete(
        telegram_user_id: int, entry_id: int, scope: str = "group"
    ) -> dict:
        calls.append((telegram_user_id, entry_id, scope))
        return {"deleted": True}

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        if calls:
            return [{**SCHEDULE[0], "weekday": 2}]
        return [
            {**SCHEDULE[0], "weekday": 2},
            {**SCHEDULE[1], "weekday": 2},
        ]

    _patch(
        monkeypatch,
        delete_schedule_entry=fake_delete,
        list_schedule=fake_schedule,
        get_my_group=fake_status,
    )

    await feed_callback(dp, bot, "sched_del:group:4:2", 1001)

    # Сначала подтверждение, без записи.
    assert calls == []
    confirm = session_fake.edits[-1]
    assert "Удалить пару «Физика»?" in confirm["text"]
    assert _buttons(confirm["reply_markup"]) == [
        "sched_del_ok:group:4:2",
        "sched_del_cancel:group:2",
    ]

    await feed_callback(dp, bot, "sched_del_ok:group:4:2", 1001)

    assert calls == [(1001, 4, "group")]
    edited = session_fake.edits[-1]
    assert "• Математика" in edited["text"]
    assert "• Физика" not in edited["text"]
    assert _buttons(edited["reply_markup"]) == [
        "sched_del:group:3:2",
        "sched_add:group:2",
        "sched_fill:group:2",
        "sched_cfg:group",
    ]
    assert session_fake.answered[-1]["text"] == "Удалено"


@pytest.mark.anyio
async def test_delete_entry_403_shows_owner_only_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{**SCHEDULE[0], "weekday": 2}]

    _patch(
        monkeypatch,
        delete_schedule_entry=fake_delete,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_del:group:4:2", 1002)
    await feed_callback(dp, bot, "sched_del_ok:group:4:2", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_delete_entry_404_shows_not_found_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(404, "Schedule entry not found")

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{**SCHEDULE[0], "weekday": 2}]

    _patch(
        monkeypatch,
        delete_schedule_entry=fake_delete,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_del:personal:99:2", 1001)
    await feed_callback(dp, bot, "sched_del_ok:personal:99:2", 1001)

    assert session_fake.answered[-1]["text"] == "Запись не найдена"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_empty_subject_name_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(*args, **kwargs) -> dict:
        calls.append((args, kwargs))
        return {}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
    )

    await feed_callback(dp, bot, "sched_add:group:2", 1001)
    await feed_message(dp, bot, "   ", 1001)

    # Пробелы не уходят запросом: просим название ещё раз.
    assert calls == []
    assert "не может быть пустым" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    assert (await _data(dp, bot, 1001))["weekday"] == 2


@pytest.mark.anyio
async def test_text_on_subject_step_does_not_start_homework_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Текст на шаге заполнения дня идёт в разбор расписания, а не в ДЗ."""
    homework_drafts: list[tuple] = []
    schedule_drafts: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_homework_draft(*args, **kwargs) -> dict:
        homework_drafts.append((args, kwargs))
        return {}

    async def fake_schedule_draft(*args, **kwargs) -> dict:
        schedule_drafts.append((args, kwargs))
        return {"slots": [], "new_subjects": [], "schedule_mode": "weekly"}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_homework=fake_homework_draft,
        draft_schedule=fake_schedule_draft,
    )

    await feed_callback(dp, bot, "sched_fill:group:2", 1001)
    await feed_message(dp, bot, "Физика", 1001)

    assert homework_drafts == []
    assert len(schedule_drafts) == 1
    assert schedule_drafts[0][1]["fixed_weekday"] == 2
    # Слоты не распознались — остаёмся в том же состоянии и просим иначе.
    assert "Не удалось распознать предметы" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state


# --- режим расписания ---


@pytest.mark.anyio
async def test_owner_switches_to_biweekly_with_parity(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка режима → выбор недели → POST /schedule/mode → меню настройки."""
    mode_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_mode(
        telegram_user_id: int, schedule_mode: str, current_week_parity=None
    ) -> dict:
        mode_calls.append((telegram_user_id, schedule_mode, current_week_parity))
        return {"schedule_mode": "biweekly", "current_week_parity": "odd"}

    async def fake_status_after(telegram_user_id: int) -> dict:
        return BIWEEKLY_STATUS

    _patch(
        monkeypatch,
        set_schedule_mode=fake_mode,
        get_my_group=fake_status_after,
    )

    await feed_callback(dp, bot, "sched_mode:biweekly", 1001)
    assert session_fake.edits[-1]["text"] == (
        "Какая неделя идёт сейчас?\nСейчас: нечётная."
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_parity:odd",
        "sched_parity:even",
        "sched_parity_cancel",
    ]
    # До выбора чётности режим не меняем: бэкенду не от чего отсчитывать.
    assert mode_calls == []

    await feed_callback(dp, bot, "sched_parity:odd", 1001)

    assert mode_calls == [(1001, "biweekly", "odd")]
    assert session_fake.answered[-1]["text"] == "Режим обновлён"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:group",
        "sched_imp:start:group",
        "sched_mode",
        "sched_back",
    ]


@pytest.mark.anyio
async def test_owner_switches_back_to_weekly(
    dp, bot, session_fake, monkeypatch
) -> None:
    mode_calls: list[tuple] = []

    async def fake_mode(
        telegram_user_id: int, schedule_mode: str, current_week_parity=None
    ) -> dict:
        mode_calls.append((telegram_user_id, schedule_mode, current_week_parity))
        return {"schedule_mode": "weekly", "current_week_parity": None}

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(
        monkeypatch,
        set_schedule_mode=fake_mode,
        get_my_group=fake_status,
    )

    await feed_callback(dp, bot, "sched_mode:weekly", 1001)

    assert mode_calls == [(1001, "weekly", None)]
    assert session_fake.answered[-1]["text"] == "Включён режим одной недели"
    assert "Пары с пометкой (чёт)/(нечёт) останутся" in session_fake.edits[-1]["text"]
    assert _buttons(session_fake.edits[-1]["reply_markup"])[-2] == "sched_mode"


@pytest.mark.anyio
async def test_non_owner_cannot_open_mode_switch(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_mode:biweekly", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_non_owner_parity_switch_is_rejected_by_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка могла остаться в истории чата — 403 бэкенда показывает алерт."""

    async def fake_mode(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False}

    _patch(monkeypatch, set_schedule_mode=fake_mode, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_parity:even", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    # Остаёмся в manage, но групповой экран участнику не показываем.
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_mode_menu_shows_current_mode_and_cancel_returns_manage(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return BIWEEKLY_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_mode", 1001)

    text = session_fake.edits[-1]["text"]
    assert "Режим недели" in text
    assert "Режим: две недели" in text
    assert "Текущая неделя: нечётная (" in text
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_mode:weekly",
        "sched_mode:biweekly",
        "sched_mode_cancel",
    ]

    await feed_callback(dp, bot, "sched_mode_cancel", 1001)

    # Отмена вернула в manage без смены режима.
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:group",
        "sched_imp:start:group",
        "sched_mode",
        "sched_back",
    ]


@pytest.mark.anyio
async def test_mode_error_returns_to_manage_with_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_mode(*args, **kwargs) -> dict:
        raise ApiError(500, "backend down")

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, set_schedule_mode=fake_mode, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_mode:weekly", 1001)

    assert session_fake.answered[-1]["text"] == (
        "Сервис временно недоступен, попробуйте через минуту."
    )
    assert session_fake.answered[-1]["show_alert"] is True
    # Пользователь остаётся в manage, а не на промежуточном экране.
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_edit:group",
        "sched_imp:start:group",
        "sched_mode",
        "sched_back",
    ]


# --- импорт расписания (Шаг 14.3б) ---


DRAFT_RESPONSE = {
    "slots": [
        {
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "is_new_subject": True,
        },
        {
            "weekday": 2,
            "subject": "Физика",
            "week_type": "every",
            "is_new_subject": False,
        },
    ],
    "new_subjects": ["Математика"],
    "schedule_mode": "weekly",
}

NORMALIZED_SLOTS = [
    {"weekday": 0, "subject": "Математика", "week_type": "every"},
    {"weekday": 2, "subject": "Физика", "week_type": "every"},
]


def _patch_download(monkeypatch: pytest.MonkeyPatch, data: bytes = b"file-bytes") -> list:
    """Подменить скачивание из Telegram и вернуть журнал вызовов."""
    calls: list = []

    async def fake_download(bot, file_id: str) -> bytes:
        calls.append(file_id)
        return data

    monkeypatch.setattr(schedule_handlers, "_download_file_bytes", fake_download)
    return calls


def _document(
    file_name: str,
    *,
    file_size: int | None = None,
    mime_type: str | None = "text/csv",
) -> dict:
    payload: dict = {
        "file_id": "document-file-id",
        "file_unique_id": "u-document",
        "file_name": file_name,
    }
    if file_size is not None:
        payload["file_size"] = file_size
    if mime_type is not None:
        payload["mime_type"] = mime_type
    return payload


async def _reach_preview(
    dp,
    bot,
    session_fake,
    monkeypatch,
    *,
    user_id: int = 1001,
    status: dict | None = None,
    scope: str = "group",
) -> int:
    """Дойти до предпросмотра импорта: старт + текст. Возвращает id сообщения."""
    async def fake_status(telegram_user_id: int) -> dict:
        return status or GROUP_STATUS

    async def fake_draft(telegram_user_id: int, import_scope: str, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
    )
    await feed_callback(dp, bot, f"sched_imp:start:{scope}", user_id)
    await feed_message(dp, bot, "Пн: математика, физика", user_id, update_id=5)
    return session_fake.sent[-1]["message_id"]


@pytest.mark.anyio
async def test_import_start_for_group_owner_waits_for_input(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)

    last = session_fake.edits[-1]
    assert "Область импорта: 👥 Общее" in last["text"]
    assert "Отправьте расписание одним сообщением" in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "sched_imp:scope:group",
        "sched_imp:scope:personal",
        "sched_imp:cancel",
    ]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state
    data = await _data(dp, bot, 1001)
    assert data["import_scope"] == "group"
    assert data["import_is_owner"] is True


@pytest.mark.anyio
async def test_import_start_for_group_is_owner_only(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "has_personal_schedule": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:group", 1002)

    assert session_fake.answered[-1]["text"] == "Доступно только владельцу группы."
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []
    assert await _state(dp, bot, 1002) is None


@pytest.mark.anyio
async def test_import_start_for_personal_available_to_participant(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:personal", 1002)

    assert await _state(dp, bot, 1002) == ScheduleStates.waiting_for_import.state
    assert (await _data(dp, bot, 1002))["import_scope"] == "personal"
    assert "Отправьте расписание одним сообщением" in session_fake.edits[-1]["text"]
    # Участнику доступна только личная область (6.2).
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_imp:scope:personal",
        "sched_imp:cancel",
    ]


@pytest.mark.anyio
async def test_import_text_sends_draft_and_shows_preview(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Текст в waiting_for_import уходит в draft_schedule, а не в разбор ДЗ."""
    draft_calls: list[tuple] = []
    homework_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(telegram_user_id: int, scope: str, **kwargs) -> dict:
        draft_calls.append((telegram_user_id, scope, kwargs))
        return DRAFT_RESPONSE

    async def fake_homework_draft(*args, **kwargs) -> dict:
        homework_calls.append((args, kwargs))
        return {}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        draft_homework=fake_homework_draft,
    )

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(dp, bot, "  Пн: математика, физика  ", 1001, update_id=5)

    assert draft_calls == [(1001, "group", {"raw_text": "Пн: математика, физика"})]
    assert homework_calls == []
    assert session_fake.actions[-1]["action"] == "typing"

    last = session_fake.sent[-1]
    assert "Распознанное расписание" in last["text"]
    assert "Область импорта: 👥 Общее" in last["text"]
    assert "Распознано пар: 2" in last["text"]
    assert "• Математика" in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "sched_imp:save:append",
        "sched_imp:replace",
        "sched_imp:discard",
        "sched_imp:discard",
    ]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state
    data = await _data(dp, bot, 1001)
    assert data["import_scope"] == "group"
    assert data["import_slots"] == NORMALIZED_SLOTS
    assert data["import_draft_message_id"] == last["message_id"]


@pytest.mark.anyio
async def test_import_photo_sends_base64_jpeg(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(telegram_user_id: int, scope: str, **kwargs) -> dict:
        calls.append({"user_id": telegram_user_id, "scope": scope, **kwargs})
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)
    downloads = _patch_download(monkeypatch, b"photo-bytes")

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        photo=photo_sizes(file_id="photo-file-id", file_size=1024),
    )

    assert downloads == ["photo-file-id"]
    assert calls == [
        {
            "user_id": 1001,
            "scope": "group",
            "file_base64": base64.b64encode(b"photo-bytes").decode("ascii"),
            "filename": "schedule.jpg",
            "mime_type": "image/jpeg",
        }
    ]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("file_name", "mime_type"),
    [
        ("raspisanie.csv", "text/csv"),
        (
            "raspisanie.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ],
)
async def test_import_document_sends_filename_and_mime(
    dp, bot, session_fake, monkeypatch, file_name: str, mime_type: str
) -> None:
    calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(telegram_user_id: int, scope: str, **kwargs) -> dict:
        calls.append(kwargs)
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)
    _patch_download(monkeypatch, b"table-bytes")

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        document=_document(file_name, file_size=2048, mime_type=mime_type),
    )

    assert calls == [
        {
            "file_base64": base64.b64encode(b"table-bytes").decode("ascii"),
            "filename": file_name,
            "mime_type": mime_type,
        }
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("file_name", ["plan.pdf", "notes.docx"])
async def test_import_rejects_unsupported_document_format(
    dp, bot, session_fake, monkeypatch, file_name: str
) -> None:
    calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        calls.append(kwargs)
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)
    downloads = _patch_download(monkeypatch)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp, bot, None, 1001, update_id=6, document=document_object(file_name=file_name)
    )

    assert calls == []
    assert downloads == []
    assert session_fake.sent[-1]["text"] == (
        "Поддерживаются только фото (JPG, PNG, WEBP) и таблицы (CSV, XLSX)."
    )
    # Состояние не сбрасываем: можно прислать другой файл.
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_rejects_file_larger_than_limit(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        calls.append(kwargs)
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)
    downloads = _patch_download(monkeypatch)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        photo=photo_sizes(file_size=schedule_handlers.MAX_SCHEDULE_FILE_BYTES + 1),
    )

    assert calls == []
    assert downloads == []
    assert session_fake.sent[-1]["text"] == "Файл слишком большой (максимум 10 МБ)."
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_other_media_asks_for_photo_or_text(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        sticker={
            "file_id": "sticker-id",
            "file_unique_id": "u-sticker",
            "type": "regular",
            "width": 512,
            "height": 512,
            "is_animated": False,
            "is_video": False,
        },
    )

    assert session_fake.sent[-1]["text"] == (
        "Отправьте фото, таблицу (CSV/XLSX) или текст расписания."
    )
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_without_slots_keeps_waiting(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return {"slots": [], "new_subjects": [], "schedule_mode": "weekly"}

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(dp, bot, "ничего не понял", 1001, update_id=5)

    assert "Не удалось найти пары" in session_fake.sent[-1]["text"]
    assert _buttons(session_fake.sent[-1]["reply_markup"]) == [
        "sched_imp:scope:group",
        "sched_imp:scope:personal",
        "sched_imp:cancel",
    ]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_parse_error_keeps_waiting(
    dp, bot, session_fake, monkeypatch
) -> None:
    """400 от разбора — можно прислать другой файл, состояние не сбрасываем."""
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(400, "Unsupported file format")

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(dp, bot, "Пн: матан", 1001, update_id=5)

    assert session_fake.sent[-1]["text"] == (
        "Не удалось разобрать файл или текст. Проверьте формат и попробуйте ещё раз."
    )
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_xls_document_reaches_backend_and_shows_hint(
    dp, bot, session_fake, monkeypatch
) -> None:
    """.xls пропускаем до бэкенда: его cause (400 detail) превращается в подсказку."""
    calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(telegram_user_id: int, scope: str, **kwargs) -> dict:
        calls.append(kwargs)
        raise ApiError(
            400, "Формат .xls не поддерживается, пересохраните файл в .xlsx или .csv"
        )

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)
    _patch_download(monkeypatch, b"old-excel-bytes")

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        document=_document(
            "schedule.xls",
            file_size=2048,
            mime_type="application/vnd.ms-excel",
        ),
    )

    assert calls[0]["filename"] == "schedule.xls"
    assert calls[0]["mime_type"] == "application/vnd.ms-excel"
    assert session_fake.sent[-1]["text"] == (
        "Формат .xls не поддерживается. Пересохраните файл в .xlsx или .csv "
        "и отправьте снова."
    )
    # Пользователь может сразу прислать правильный файл.
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state


@pytest.mark.anyio
async def test_import_service_unavailable_clears_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    """503 — повторять бессмысленно, состояние сбрасываем."""
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "LLM unavailable")

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(dp, bot, "Пн: матан", 1001, update_id=5)

    assert session_fake.sent[-1]["text"] == (
        "Сервис распознавания временно недоступен, попробуйте позже."
    )
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_import_save_append_uses_bulk_without_replace(
    dp, bot, session_fake, monkeypatch
) -> None:
    bulk_calls: list[tuple] = []

    async def fake_bulk(
        telegram_user_id: int,
        slots: list[dict],
        *,
        scope: str = "group",
        replace: bool = False,
    ) -> list[dict]:
        bulk_calls.append((telegram_user_id, slots, scope, replace))
        return []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    async def fake_schedule(
        telegram_user_id: int, scope: str = "effective", **kwargs
    ) -> list[dict]:
        return [
            {"id": 3, "weekday": TODAY.weekday(), "subject": "Математика", "week_type": "every"}
        ]

    async def fake_homework(*args, **kwargs) -> list[dict]:
        return []

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
        list_schedule=fake_schedule,
        list_homework=fake_homework,
    )

    preview_id = await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp, bot, "sched_imp:save:append", 1001, message_id=preview_id, update_id=9
    )

    assert bulk_calls == [(1001, NORMALIZED_SLOTS, "group", False)]
    assert await _state(dp, bot, 1001) is None
    assert session_fake.answered[-1]["text"] == "Сохранено"
    # После сохранения открывается «Эта неделя» выбранной области (6.6).
    edited = session_fake.edits[-1]
    assert "<b>Эта неделя</b>" in edited["text"]
    assert "Математика" in edited["text"]


@pytest.mark.anyio
async def test_import_save_replace_passes_replace_flag(
    dp, bot, session_fake, monkeypatch
) -> None:
    bulk_calls: list[tuple] = []

    async def fake_bulk(
        telegram_user_id: int,
        slots: list[dict],
        *,
        scope: str = "group",
        replace: bool = False,
    ) -> list[dict]:
        bulk_calls.append((telegram_user_id, slots, scope, replace))
        return []

    async def fake_status(telegram_user_id: int) -> dict:
        return PERSONAL_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    async def fake_schedule(
        telegram_user_id: int, scope: str = "effective", **kwargs
    ) -> list[dict]:
        return [
            {"id": 3, "weekday": TODAY.weekday(), "subject": "Математика", "week_type": "every"}
        ]

    async def fake_homework(*args, **kwargs) -> list[dict]:
        return []

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
        list_schedule=fake_schedule,
        list_homework=fake_homework,
    )

    preview_id = await _reach_preview(
        dp,
        bot,
        session_fake,
        monkeypatch,
        user_id=1002,
        status=PERSONAL_STATUS,
        scope="personal",
    )
    # Первый клик только спрашивает подтверждение — ничего не удаляет.
    await feed_callback(
        dp, bot, "sched_imp:replace", 1002, message_id=preview_id, update_id=9
    )
    assert bulk_calls == []
    assert session_fake.edits[-1]["text"] == (
        "Заменить расписание целиком? Текущие пары будут удалены."
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_imp:replace:ok",
        "sched_imp:replace:cancel",
    ]

    # «Да, заменить» — единственный путь к замене целиком.
    await feed_callback(
        dp, bot, "sched_imp:replace:ok", 1002, message_id=preview_id, update_id=10
    )
    assert bulk_calls == [(1002, NORMALIZED_SLOTS, "personal", True)]
    assert "<b>Эта неделя</b>" in session_fake.edits[-1]["text"]
    assert session_fake.answered[-1]["text"] == "Сохранено"


@pytest.mark.anyio
async def test_import_stale_preview_button_does_not_save(
    dp, bot, session_fake, monkeypatch
) -> None:
    bulk_calls: list[tuple] = []

    async def fake_bulk(*args, **kwargs) -> list[dict]:
        bulk_calls.append((args, kwargs))
        return []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
    )

    await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp,
        bot,
        "sched_imp:save:append",
        1001,
        message_id=999,  # кнопка другого (старого) предпросмотра
        update_id=9,
    )

    assert bulk_calls == []
    assert session_fake.answered[-1]["show_alert"] is True
    assert "устарел" in session_fake.answered[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state


@pytest.mark.anyio
async def test_import_save_error_keeps_state_for_retry(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_bulk(*args, **kwargs) -> list[dict]:
        raise ApiError(400, "Slots list is empty")

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
    )

    preview_id = await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp, bot, "sched_imp:save:append", 1001, message_id=preview_id, update_id=9
    )

    assert session_fake.answered[-1]["show_alert"] is True
    # Кнопку можно нажать повторно — состояние и предпросмотр на месте.
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state


@pytest.mark.anyio
async def test_import_cancel_clears_state_and_keyboard(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_callback(dp, bot, "sched_imp:cancel", 1001, update_id=7)

    assert await _state(dp, bot, 1001) is None
    # На экране ввода отбрасывать нечего: сразу назад в `schedule.manage`.
    assert session_fake.answered[-1]["text"] == "Импорт отменён."
    assert "Общее расписание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_import_scope_switch_at_input_resets_and_reprompts(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Смена области на вводе сбрасывает незавершённый ввод (6.5)."""
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_callback(
        dp, bot, "sched_imp:scope:personal", 1001, update_id=6
    )

    data = await _data(dp, bot, 1001)
    assert data["import_scope"] == "personal"
    assert data["import_slots"] is None
    assert data["import_draft"] is None
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state
    edited = session_fake.edits[-1]
    assert "Область импорта: 👤 Личное" in edited["text"]
    marked = [b for b in edited["reply_markup"].inline_keyboard[0]]
    assert [b.text for b in marked] == ["👥 Общее", "• 👤 Личное •"]
    assert not session_fake.answered[-1]["show_alert"]


@pytest.mark.anyio
async def test_import_scope_locked_on_preview(
    dp, bot, session_fake, monkeypatch
) -> None:
    """На предпросмотре область уже зафиксирована (6.5)."""
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)

    preview_id = await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp, bot, "sched_imp:scope:personal", 1001, message_id=preview_id, update_id=9
    )

    assert session_fake.answered[-1]["text"] == (
        "Область импорта уже выбрана. Завершите импорт или отмените его."
    )
    assert session_fake.answered[-1]["show_alert"] is True
    data = await _data(dp, bot, 1001)
    assert data["import_scope"] == "group"
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state


@pytest.mark.anyio
async def test_import_back_from_preview_asks_to_discard(
    dp, bot, session_fake, monkeypatch
) -> None:
    """«Назад» и «Отмена» не теряют распознанное молча (6.6)."""
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(monkeypatch, get_my_group=fake_status, draft_schedule=fake_draft)

    preview_id = await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp, bot, "sched_imp:discard", 1001, message_id=preview_id, update_id=9
    )

    assert session_fake.edits[-1]["text"] == "Отбросить распознанное расписание?"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_imp:discard:ok",
        "sched_imp:discard:cancel",
    ]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state

    # «Отмена» возвращает к тому же предпросмотру.
    await feed_callback(
        dp, bot, "sched_imp:discard:cancel", 1001, message_id=preview_id, update_id=10
    )
    assert "Распознанное расписание" in session_fake.edits[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state

    # «Да, отбросить» удаляет черновик и возвращает в manage.
    await feed_callback(
        dp, bot, "sched_imp:discard", 1001, message_id=preview_id, update_id=11
    )
    await feed_callback(
        dp, bot, "sched_imp:discard:ok", 1001, message_id=preview_id, update_id=12
    )
    assert await _state(dp, bot, 1001) is None
    assert session_fake.answered[-1]["text"] == "Импорт отменён."
    assert "Общее расписание" in session_fake.edits[-1]["text"]


@pytest.mark.anyio
async def test_import_replace_cancel_returns_to_preview(
    dp, bot, session_fake, monkeypatch
) -> None:
    """«Отмена» в подтверждении замены ничего не удаляет (13.2)."""
    bulk_calls: list[tuple] = []

    async def fake_bulk(*args, **kwargs) -> list[dict]:
        bulk_calls.append((args, kwargs))
        return []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        return DRAFT_RESPONSE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
    )

    preview_id = await _reach_preview(dp, bot, session_fake, monkeypatch)
    await feed_callback(
        dp, bot, "sched_imp:replace", 1001, message_id=preview_id, update_id=9
    )
    await feed_callback(
        dp, bot, "sched_imp:replace:cancel", 1001, message_id=preview_id, update_id=10
    )

    assert bulk_calls == []
    assert "Распознанное расписание" in session_fake.edits[-1]["text"]
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_imp:save:append",
        "sched_imp:replace",
        "sched_imp:discard",
        "sched_imp:discard",
    ]


# --- Шаг 19: быстрое заполнение дня и задания в неделе ---


@pytest.mark.anyio
async def test_day_fill_falls_back_to_single_subject_on_503(
    dp, bot, session_fake, monkeypatch
) -> None:
    """LLM недоступна, но одно название предмета сохраняется напрямую."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "LLM service is temporarily unavailable")

    async def fake_add(
        telegram_user_id: int,
        weekday: int,
        subject: str,
        week_type: str = "every",
        scope: str = "group",
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type, scope))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{"id": 5, "weekday": 2, "subject": "Химия", "week_type": "every"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_fill:group:2", 1001)
    await feed_message(dp, bot, "  Химия  ", 1001)

    assert added == [(1001, 2, "Химия", "every", "group")]
    sent = session_fake.sent[-1]
    assert "✅ Добавлено пар: 1" in sent["text"]
    assert "• Химия" in sent["text"]
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_day_fill_multi_list_on_503_reports_unavailable(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Список пар без LLM не сохраняем: честно говорим о недоступности сервиса."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        raise ApiError(503, "LLM service is temporarily unavailable")

    async def fake_add(*args, **kwargs) -> dict:
        added.append((args, kwargs))
        return {}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        add_schedule_entry=fake_add,
    )

    await feed_callback(dp, bot, "sched_fill:group:2", 1001)
    await feed_message(dp, bot, "Математика, физика (чёт)", 1001)

    assert added == []
    assert "Сервис распознавания временно недоступен" in session_fake.sent[-1]["text"]
    # Состояние сохраняем: пользователь может повторить ввод.
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state


@pytest.mark.anyio
async def test_day_fill_network_error_falls_back_to_single_subject(
    dp, bot, session_fake, monkeypatch
) -> None:
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        raise httpx.ConnectError("backend down")

    async def fake_add(
        telegram_user_id: int,
        weekday: int,
        subject: str,
        week_type: str = "every",
        scope: str = "group",
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type, scope))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{"id": 5, "weekday": 2, "subject": "История", "week_type": "every"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:group:2", 1001)
    await feed_message(dp, bot, "История", 1001)

    assert added == [(1001, 2, "История", "every", "group")]
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_week_view_shows_homework_next_to_subjects(
    dp, bot, session_fake, monkeypatch
) -> None:
    monday = TODAY - timedelta(days=TODAY.weekday())
    wednesday = monday + timedelta(days=2)
    entries = [
        {"id": 1, "weekday": 0, "subject": "Математика", "week_type": "every"},
        {"id": 2, "weekday": 2, "subject": "Физика", "week_type": "every"},
    ]
    items = [
        {
            "id": 10,
            "subject": "Математика",
            "description": "№5",
            "deadline": monday.isoformat(),
            "completed_by": [],
        },
        {
            "id": 11,
            "subject": "Физика",
            "description": "лаб 2",
            "deadline": wednesday.isoformat(),
            "completed_by": [],
        },
        {
            "id": 12,
            "subject": "История",
            "description": "викторина",
            "deadline": None,
            "completed_by": [],
        },
    ]

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return entries

    async def fake_list(telegram_user_id: int, include_archived: bool = False, sort_by=None):
        assert include_archived is False
        return items

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        list_schedule=fake_schedule,
        list_homework=fake_list,
    )

    await feed_message(dp, bot, "/schedule", 1001)
    await feed_callback(dp, bot, "sched_view:week", 1001)

    text = session_fake.edits[-1]["text"]
    assert "<b>Понедельник</b>" in text and "└ №5" in text
    assert "<b>Среда</b>" in text and "└ лаб 2" in text
    # Задание без подходящего предмета в расписание не подставляется.
    assert "викторина" not in text
    # Одно задание не дублируется на нескольких днях.
    assert text.count("№5") == 1


# --- альбом в одном сообщении (Шаг 22.2) ---


ALBUM_DRAFT_RESPONSE = {
    "slots": [
        {
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "is_new_subject": False,
            "lesson_number": 1,
            "lesson_time": "08:00–09:30",
            "room": "А-101",
            "teacher": "Иванов И.И.",
        }
    ],
    "new_subjects": [],
    "schedule_mode": "weekly",
}


@pytest.mark.anyio
async def test_import_album_collects_photos_into_one_draft_call(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Два фото с общим media_group_id → ОДИН draft_schedule(files=[...])."""
    draft_calls: list[dict] = []
    saved: list[list[dict]] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(telegram_user_id: int, scope: str, **kwargs) -> dict:
        draft_calls.append({"user_id": telegram_user_id, "scope": scope, **kwargs})
        return ALBUM_DRAFT_RESPONSE

    async def fake_bulk(telegram_user_id: int, slots: list[dict], **kwargs):
        saved.append(slots)
        return []

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
        bulk_save_schedule=fake_bulk,
    )
    downloads = _patch_download(monkeypatch, b"photo-bytes")
    # Константа подменяется на минимально возможную: 0.0 дал бы гонку между
    # двумя апдейтами (таймер может сработать между ними), а 0.05 c всё равно
    # на порядки быстрее боевых 0.7 c.
    monkeypatch.setattr(schedule_handlers, "ALBUM_COLLECT_DELAY", 0.05)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=6,
        photo=photo_sizes(file_id="photo-1", file_size=1024),
        media_group_id="album-1",
        caption="Расписание 1 курс",
    )
    await feed_message(
        dp,
        bot,
        None,
        1001,
        update_id=7,
        photo=photo_sizes(file_id="photo-2", file_size=1024),
        media_group_id="album-1",
    )
    # Дать таймеру альбома сработать.
    await asyncio.sleep(0.1)

    assert downloads == ["photo-1", "photo-2"]
    assert len(draft_calls) == 1
    call = draft_calls[0]
    assert call["user_id"] == 1001
    assert call["scope"] == "group"
    assert call["raw_text"] == "Расписание 1 курс"
    encoded = base64.b64encode(b"photo-bytes").decode("ascii")
    assert call["files"] == [
        {
            "file_base64": encoded,
            "filename": "schedule_1.jpg",
            "mime_type": "image/jpeg",
        },
        {
            "file_base64": encoded,
            "filename": "schedule_2.jpg",
            "mime_type": "image/jpeg",
        },
    ]

    # Один общий предпросмотр, FSM — в подтверждении.
    last = session_fake.sent[-1]
    assert "Распознанное расписание" in last["text"]
    assert "1. Математика" in last["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.confirming_import.state
    data = await _data(dp, bot, 1001)
    assert data["import_slots"] == [
        {
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 1,
            "lesson_time": "08:00–09:30",
            "room": "А-101",
            "teacher": "Иванов И.И.",
        }
    ]

    # Подтверждение пробрасывает все детали пары в bulk-сохранение.
    await feed_callback(
        dp,
        bot,
        "sched_imp:save:append",
        1001,
        message_id=last["message_id"],
        update_id=8,
    )
    assert saved == [data["import_slots"]]


@pytest.mark.anyio
async def test_import_album_with_too_many_files_keeps_waiting(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Лимит 10 файлов проверяется до скачивания и разбора."""
    draft_calls: list[dict] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append(kwargs)
        return ALBUM_DRAFT_RESPONSE

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        draft_schedule=fake_draft,
    )
    downloads = _patch_download(monkeypatch)
    # Здесь нулевая задержка не годится: 11 последовательных апдейтов не
    # успевают собраться до таймера. Берём задержку с запасом на всю пачку.
    monkeypatch.setattr(schedule_handlers, "ALBUM_COLLECT_DELAY", 0.6)

    await feed_callback(dp, bot, "sched_imp:start:group", 1001)
    for index in range(schedule_handlers.MAX_SCHEDULE_ALBUM_FILES + 1):
        await feed_message(
            dp,
            bot,
            None,
            1001,
            update_id=10 + index,
            photo=photo_sizes(file_id=f"photo-{index}", file_size=1024),
            media_group_id="album-big",
        )
    await asyncio.sleep(0.7)

    assert draft_calls == []
    assert downloads == []
    assert "максимум 10" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_import.state
