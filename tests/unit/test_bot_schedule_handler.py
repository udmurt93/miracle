"""Тесты хендлеров расписания (bot/handlers/schedule.py) — UX 14.3а.

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` со всеми роутерами — это проверяет, что текст в
`waiting_for_subject` не уезжает в разбор ДЗ из `homework.py`.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import WEEKDAY_NAMES
from bot.states import ScheduleStates
from tests.unit.conftest import feed_callback, feed_message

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

    assert "Вы ещё не в группе." in session_fake.sent[-1]["text"]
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
    assert "Расписание пока не заполнено." in last["text"]
    assert "/list" in last["text"]
    assert _buttons(last["reply_markup"]) == [
        "sched_cfg:group",
        "sched_cfg:personal",
        "sched_view:today",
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
    # Просмотр всегда берёт действующее расписание (личное → общее).
    assert scopes == ["effective"]
    assert _buttons(last["reply_markup"]) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:week",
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

    await feed_callback(dp, bot, "sched_view:week", 1001)
    assert session_fake.edits[-1]["text"].startswith("📅 <b>Расписание</b>")
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[0][2].text == (
        "• Неделя •"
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
        "sched_view:today",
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
        "sched_clear",
        "sched_view:today",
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
        "sched_edit:group",
        "sched_mode:biweekly",
        "sched_view:today",
    ]


@pytest.mark.anyio
async def test_non_owner_cannot_open_group_settings(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "has_personal_schedule": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_cfg:group", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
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

    assert session_fake.answered[-1]["text"] == "Только для владельца"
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
        "sched_edit:personal",
        "sched_clear",
        "sched_view:today",
    ]
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard[1][0].text == (
        "↩️ Вернуться к расписанию группы"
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
async def test_clear_personal_schedule_redraws_menu(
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

    assert calls == [1001]
    assert session_fake.answered[-1]["text"] == "Личное расписание сброшено"
    # Личного больше нет, общее есть: предлагаем скопировать его заново.
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_copy",
        "sched_edit:personal",
        "sched_view:today",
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
        "sched_edit:group",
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
        "sched_edit:personal",
    ]


@pytest.mark.anyio
async def test_add_entry_full_cycle_for_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    """«Добавить» → предмет → слот сохранён в общем расписании."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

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
        return [{**SCHEDULE[0], "id": 5, "weekday": 2, "subject": "Химия"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:group:2", 1001)
    assert session_fake.edits[-1]["text"] == (
        "День: Среда. Напишите название предмета:"
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == ["sched_add:cancel"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    data = await _data(dp, bot, 1001)
    assert data["weekday"] == 2
    assert data["scope"] == "group"
    assert data["week_type"] == "every"

    await feed_message(dp, bot, "  Химия  ", 1001)

    assert added == [(1001, 2, "Химия", "every", "group")]
    sent = session_fake.sent[-1]
    assert sent["parse_mode"] == "HTML"
    assert sent["text"].startswith("Предмет добавлен в расписание.")
    assert "• Химия" in sent["text"]
    assert _buttons(sent["reply_markup"]) == [
        "sched_del:group:5:2",
        "sched_add:group:2",
        "sched_edit:group",
    ]
    # Состояние сброшено: следующий текст — снова новое ДЗ.
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_add_entry_full_cycle_for_personal(
    dp, bot, session_fake, monkeypatch
) -> None:
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return PERSONAL_STATUS

    async def fake_add(
        telegram_user_id: int,
        weekday: int,
        subject: str,
        week_type: str = "every",
        scope: str = "group",
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type, scope))
        return {"id": 6, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int, scope: str = "effective"):
        return [{"id": 6, "weekday": 4, "subject": "История", "week_type": "every"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:personal:4", 1002)
    await feed_message(dp, bot, "История", 1002)

    assert added == [(1002, 4, "История", "every", "personal")]
    assert _buttons(session_fake.sent[-1]["reply_markup"])[0] == (
        "sched_del:personal:6:4"
    )


@pytest.mark.anyio
async def test_biweekly_add_asks_week_type_with_scope_and_day(
    dp, bot, session_fake, monkeypatch
) -> None:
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

    await feed_callback(dp, bot, "sched_add:personal:1", 1002)
    assert session_fake.edits[-1]["text"] == (
        "День: Вторник. На какой неделе проходит предмет?"
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_wtype:personal:1:every",
        "sched_wtype:personal:1:odd",
        "sched_wtype:personal:1:even",
        "sched_add:cancel",
    ]
    assert await _state(dp, bot, 1002) == ScheduleStates.waiting_for_week_type.state

    await feed_callback(dp, bot, "sched_wtype:personal:1:even", 1002)
    assert session_fake.edits[-1]["text"] == (
        "День: Вторник (чётная). Напишите название предмета:"
    )

    await feed_message(dp, bot, "  Физика  ", 1002)

    assert added == [(1002, 1, "Физика", "even", "personal")]
    assert await _state(dp, bot, 1002) is None


@pytest.mark.anyio
async def test_non_owner_cannot_start_adding_to_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_add:group:2", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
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
        return [{**SCHEDULE[0], "weekday": 2}]

    _patch(
        monkeypatch,
        delete_schedule_entry=fake_delete,
        list_schedule=fake_schedule,
        get_my_group=fake_status,
    )

    await feed_callback(dp, bot, "sched_del:group:4:2", 1001)

    assert calls == [(1001, 4, "group")]
    edited = session_fake.edits[-1]
    assert "• Математика" in edited["text"]
    assert "• Физика" not in edited["text"]
    assert _buttons(edited["reply_markup"]) == [
        "sched_del:group:3:2",
        "sched_add:group:2",
        "sched_edit:group",
    ]
    assert session_fake.answered[-1]["text"] == "Удалено"


@pytest.mark.anyio
async def test_delete_entry_403_shows_owner_only_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    _patch(monkeypatch, delete_schedule_entry=fake_delete)

    await feed_callback(dp, bot, "sched_del:group:4:2", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_delete_entry_404_shows_not_found_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(404, "Schedule entry not found")

    _patch(monkeypatch, delete_schedule_entry=fake_delete)

    await feed_callback(dp, bot, "sched_del:personal:99:2", 1001)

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
async def test_text_on_week_type_step_does_not_start_homework_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Текст после выбора дня в biweekly просит выбрать тип недели, а не ДЗ."""
    draft_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return BIWEEKLY_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append((args, kwargs))
        return {}

    _patch(monkeypatch, get_my_group=fake_status, draft_homework=fake_draft)

    await feed_callback(dp, bot, "sched_add:group:2", 1001)
    await feed_message(dp, bot, "Физика", 1001)

    assert draft_calls == []
    assert session_fake.sent[-1]["text"] == (
        "День: Среда. На какой неделе проходит предмет?"
    )
    assert _buttons(session_fake.sent[-1]["reply_markup"])[0] == (
        "sched_wtype:group:2:every"
    )
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_week_type.state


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
    assert session_fake.edits[-1]["text"] == "Какая неделя идёт сейчас?"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_parity:odd",
        "sched_parity:even",
        "sched_add:cancel",
    ]
    # До выбора чётности режим не меняем: бэкенду не от чего отсчитывать.
    assert mode_calls == []

    await feed_callback(dp, bot, "sched_parity:odd", 1001)

    assert mode_calls == [(1001, "biweekly", "odd")]
    assert session_fake.answered[-1]["text"] == "Режим обновлён"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_edit:group",
        "sched_mode:biweekly",
        "sched_mode:weekly",
        "sched_view:today",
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
    assert _buttons(session_fake.edits[-1]["reply_markup"])[-2] == "sched_mode:biweekly"


@pytest.mark.anyio
async def test_non_owner_cannot_open_mode_switch(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_mode:biweekly", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_non_owner_parity_switch_is_rejected_by_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка могла остаться в истории чата — 403 бэкенда показывает алерт."""

    async def fake_mode(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    _patch(monkeypatch, set_schedule_mode=fake_mode)

    await feed_callback(dp, bot, "sched_parity:even", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []
