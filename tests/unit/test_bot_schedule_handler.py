"""Тесты хендлеров расписания (bot/handlers/schedule.py).

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) мокается, Telegram
отвечает заглушкой из `tests/unit/conftest.py`. Хендлеры прогоняются через
настоящий `Dispatcher` со всеми роутерами — это проверяет, что текст в
`waiting_for_subject` не уезжает в разбор ДЗ из `homework.py`.
"""

from __future__ import annotations

import httpx
import pytest
from aiogram.fsm.storage.base import StorageKey

from bot import api_client
from bot.api_client import ApiError
from bot.states import ScheduleStates
from tests.unit.conftest import feed_callback, feed_message

GROUP_STATUS = {
    "id": 1,
    "invite_code": "ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
    "schedule_mode": "weekly",
    "current_week_parity": None,
}

BIWEEKLY_STATUS = {
    **GROUP_STATUS,
    "schedule_mode": "biweekly",
    "current_week_parity": "odd",
}

SCHEDULE = [
    {"id": 3, "weekday": 2, "subject": "Математика", "week_type": "every"},
    {"id": 4, "weekday": 2, "subject": "Физика", "week_type": "every"},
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


# --- просмотр расписания ---


@pytest.mark.anyio
async def test_schedule_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[int] = []

    async def fake_status(telegram_user_id: int):
        return None

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        calls.append(telegram_user_id)
        return SCHEDULE

    _patch(monkeypatch, get_my_group=fake_status, list_schedule=fake_schedule)

    await feed_message(dp, bot, "/schedule", 3001)

    assert "Вы ещё не в группе." in session_fake.sent[-1]["text"]
    assert session_fake.sent[-1]["reply_markup"] is not None
    # Без группы расписание даже не запрашиваем.
    assert calls == []


@pytest.mark.anyio
async def test_participant_sees_schedule_without_buttons(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": False}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return SCHEDULE

    _patch(monkeypatch, get_my_group=fake_status, list_schedule=fake_schedule)

    await feed_message(dp, bot, "/schedule", 1002)

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    assert "<b>Среда</b>" in last["text"]
    assert "• Математика" in last["text"]
    # Участник только смотрит: клавиатуры нет вообще.
    assert last["reply_markup"] is None


@pytest.mark.anyio
async def test_owner_sees_schedule_with_buttons(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return SCHEDULE

    _patch(monkeypatch, get_my_group=fake_status, list_schedule=fake_schedule)

    await feed_message(dp, bot, "/schedule", 1001)

    last = session_fake.sent[-1]
    assert last["parse_mode"] == "HTML"
    buttons = _buttons(last["reply_markup"])
    assert buttons == [
        "sched_del:3",
        "sched_del:4",
        "sched_add:start",
        "sched_mode:biweekly",
    ]


@pytest.mark.anyio
async def test_schedule_reports_service_unavailable_on_connect_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int):
        raise httpx.ConnectError("connection refused")

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_message(dp, bot, "/schedule", 3002)

    assert "Сервис временно недоступен" in session_fake.sent[-1]["text"]


# --- удаление слота ---


@pytest.mark.anyio
async def test_delete_entry_redraws_schedule_and_answers(
    dp, bot, session_fake, monkeypatch
) -> None:
    calls: list[tuple] = []

    async def fake_delete(telegram_user_id: int, entry_id: int) -> dict:
        calls.append((telegram_user_id, entry_id))
        return {"deleted": True}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        # После удаления в расписании остался один слот.
        return SCHEDULE[:1]

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(
        monkeypatch,
        delete_schedule_entry=fake_delete,
        list_schedule=fake_schedule,
        get_my_group=fake_status,
    )

    await feed_callback(dp, bot, "sched_del:4", 1001)

    assert calls == [(1001, 4)]
    edited = session_fake.edits[-1]
    assert edited["parse_mode"] == "HTML"
    assert "• Математика" in edited["text"]
    assert "• Физика" not in edited["text"]
    assert _buttons(edited["reply_markup"]) == [
        "sched_del:3",
        "sched_add:start",
        "sched_mode:biweekly",
    ]
    assert session_fake.answered[-1]["text"] == "Удалено"


@pytest.mark.anyio
async def test_delete_entry_403_shows_owner_only_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    _patch(monkeypatch, delete_schedule_entry=fake_delete)

    await feed_callback(dp, bot, "sched_del:4", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    # Сообщение не трогаем: удалить всё равно не удалось.
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_delete_entry_404_shows_not_found_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_delete(*args, **kwargs) -> dict:
        raise ApiError(404, "Schedule entry not found")

    _patch(monkeypatch, delete_schedule_entry=fake_delete)

    await feed_callback(dp, bot, "sched_del:99", 1001)

    assert session_fake.answered[-1]["text"] == "Запись не найдена"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


# --- добавление предмета ---


@pytest.mark.anyio
async def test_add_entry_full_cycle(dp, bot, session_fake, monkeypatch) -> None:
    """«Добавить предмет» → день недели → название → слот сохранён."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(
        telegram_user_id: int, weekday: int, subject: str, week_type: str = "every"
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return [{**SCHEDULE[0], "id": 5, "subject": "Химия"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    # Шаг 1: кнопка добавления.
    await feed_callback(dp, bot, "sched_add:start", 1001)
    assert session_fake.edits[-1]["text"] == "Выберите день недели:"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_day:0",
        "sched_day:1",
        "sched_day:2",
        "sched_day:3",
        "sched_day:4",
        "sched_day:5",
        "sched_day:6",
        "sched_add:cancel",
    ]

    # Шаг 2: день недели. Режим weekly — тип недели не спрашиваем.
    await feed_callback(dp, bot, "sched_day:2", 1001)
    assert session_fake.edits[-1]["text"] == (
        "День: Среда. Напишите название предмета:"
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == ["sched_add:cancel"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    assert (await _data(dp, bot, 1001))["weekday"] == 2
    assert (await _data(dp, bot, 1001))["week_type"] == "every"

    # Шаг 3: название предмета.
    await feed_message(dp, bot, "  Химия  ", 1001)

    assert added == [(1001, 2, "Химия", "every")]
    sent = session_fake.sent[-1]
    assert sent["parse_mode"] == "HTML"
    assert sent["text"].startswith("Предмет добавлен в расписание.")
    assert "• Химия" in sent["text"]
    assert _buttons(sent["reply_markup"]) == [
        "sched_del:5",
        "sched_add:start",
        "sched_mode:biweekly",
    ]
    # Состояние сброшено: следующий текст — снова новое ДЗ.
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_non_owner_cannot_start_adding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return {**GROUP_STATUS, "is_owner": False, "can_post": True}

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_add:start", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    # Выбор дня участнику не показываем.
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_text_on_weekday_step_does_not_start_homework_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Текст между «Добавить» и выбором дня остаётся в расписании."""
    draft_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append((args, kwargs))
        return {}

    _patch(monkeypatch, get_my_group=fake_status, draft_homework=fake_draft)

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_message(dp, bot, "Математика", 1001)

    assert draft_calls == []
    assert session_fake.sent[-1]["text"] == "Выберите день недели:"
    assert _buttons(session_fake.sent[-1]["reply_markup"])[0] == "sched_day:0"
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_weekday.state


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

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:2", 1001)
    await feed_message(dp, bot, "Физика", 1001)

    assert draft_calls == []
    assert session_fake.sent[-1]["text"] == (
        "День: Среда. На какой неделе проходит предмет?"
    )
    assert _buttons(session_fake.sent[-1]["reply_markup"])[0] == "sched_wtype:every"
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_week_type.state


@pytest.mark.anyio
async def test_text_on_parity_step_does_not_start_homework_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Текст между «Режим: 2 недели» и выбором чётности не уходит в ДЗ."""
    draft_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append((args, kwargs))
        return {}

    _patch(monkeypatch, get_my_group=fake_status, draft_homework=fake_draft)

    await feed_callback(dp, bot, "sched_mode:biweekly", 1001)
    await feed_message(dp, bot, "нечётная", 1001)

    assert draft_calls == []
    assert session_fake.sent[-1]["text"] == "Какая неделя идёт сейчас?"
    assert _buttons(session_fake.sent[-1]["reply_markup"])[0] == "sched_parity:odd"
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_parity.state


@pytest.mark.anyio
async def test_add_cancel_clears_state_and_keyboard(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    _patch(monkeypatch, get_my_group=fake_status)

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:1", 1001)
    await feed_callback(dp, bot, "sched_add:cancel", 1001)

    assert session_fake.edits[-1]["text"] == "Добавление отменено."
    assert session_fake.edits[-1]["reply_markup"].inline_keyboard == []
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_subject_text_does_not_start_homework_draft(
    dp, bot, session_fake, monkeypatch
) -> None:
    draft_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(
        telegram_user_id: int, weekday: int, subject: str, week_type: str = "every"
    ) -> dict:
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return [{**SCHEDULE[0], "id": 5, "subject": "Химия"}]

    async def fake_draft(*args, **kwargs) -> dict:
        draft_calls.append((args, kwargs))
        return {}

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
        draft_homework=fake_draft,
    )

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:2", 1001)
    await feed_message(dp, bot, "Химия", 1001)

    # Текст ушёл в расписание, а не в разбор ДЗ.
    assert draft_calls == []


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

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:2", 1001)
    await feed_message(dp, bot, "   ", 1001)

    # Пробелы не уходят запросом: просим название ещё раз.
    assert calls == []
    assert "не может быть пустым" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    assert (await _data(dp, bot, 1001))["weekday"] == 2


@pytest.mark.anyio
async def test_backend_empty_subject_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    """400 от бэкенда тоже не сбрасывает состояние — можно повторить ввод."""

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(*args, **kwargs) -> dict:
        raise ApiError(400, "Subject name must not be empty")

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
    )

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:2", 1001)
    await feed_message(dp, bot, "Математика", 1001)

    assert "не может быть пустым" in session_fake.sent[-1]["text"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state


@pytest.mark.anyio
async def test_add_entry_403_clears_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
    )

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:2", 1001)
    await feed_message(dp, bot, "Математика", 1001)

    assert session_fake.sent[-1]["text"] == "Только для владельца"
    assert await _state(dp, bot, 1001) is None


# --- режим расписания и чётность недель (Шаг 13.3) ---


@pytest.mark.anyio
async def test_owner_switches_to_biweekly_with_parity(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка режима → выбор недели → POST /schedule/mode → вид biweekly."""
    mode_calls: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_mode(
        telegram_user_id: int, schedule_mode: str, current_week_parity=None
    ) -> dict:
        mode_calls.append((telegram_user_id, schedule_mode, current_week_parity))
        return {"schedule_mode": "biweekly", "current_week_parity": "odd"}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return [{"id": 3, "weekday": 2, "subject": "Математика", "week_type": "every"}]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        set_schedule_mode=fake_mode,
        list_schedule=fake_schedule,
    )

    # Шаг 1: включаем режим — сначала спрашиваем, какая неделя идёт сейчас.
    await feed_callback(dp, bot, "sched_mode:biweekly", 1001)
    assert session_fake.edits[-1]["text"] == "Какая неделя идёт сейчас?"
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_parity:odd",
        "sched_parity:even",
        "sched_add:cancel",
    ]
    # До выбора чётности режим не меняем: бэкенду не от чего отсчитывать.
    assert mode_calls == []

    # Шаг 2: выбрали нечётную текущую неделю.
    await feed_callback(dp, bot, "sched_parity:odd", 1001)

    assert mode_calls == [(1001, "biweekly", "odd")]
    edited = session_fake.edits[-1]
    assert edited["text"].startswith("📅 Режим: 2 недели (сейчас нечётная)")
    assert "• Математика" in edited["text"]
    assert _buttons(edited["reply_markup"]) == [
        "sched_del:3",
        "sched_add:start",
        "sched_mode:biweekly",
        "sched_mode:weekly",
    ]
    assert session_fake.answered[-1]["text"] == "Режим обновлён"


@pytest.mark.anyio
async def test_owner_switches_back_to_weekly(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Возврат в одну неделю: шапки нет, а старые odd/even-слоты поясняются."""
    mode_calls: list[tuple] = []

    async def fake_mode(
        telegram_user_id: int, schedule_mode: str, current_week_parity=None
    ) -> dict:
        mode_calls.append((telegram_user_id, schedule_mode, current_week_parity))
        return {"schedule_mode": "weekly", "current_week_parity": None}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        # Слот odd остался: режим не стирает данные (решение 13.1).
        return [{"id": 3, "weekday": 2, "subject": "Физкультура", "week_type": "odd"}]

    _patch(
        monkeypatch,
        list_schedule=fake_schedule,
        set_schedule_mode=fake_mode,
    )

    await feed_callback(dp, bot, "sched_mode:weekly", 1001)

    assert mode_calls == [(1001, "weekly", None)]
    edited = session_fake.edits[-1]
    assert "📅 Режим: 2 недели" not in edited["text"]
    assert "• Физкультура (нечёт)" in edited["text"]
    assert "не учитываются в сроках" in edited["text"]
    assert _buttons(edited["reply_markup"])[-1] == "sched_mode:biweekly"
    assert session_fake.answered[-1]["text"] == "Включён режим одной недели"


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
    # Выбор чётности участнику не показываем.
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


@pytest.mark.anyio
async def test_non_owner_weekly_switch_is_rejected_by_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_mode(*args, **kwargs) -> dict:
        raise ApiError(403, "Only the group owner can change the schedule")

    _patch(monkeypatch, set_schedule_mode=fake_mode)

    await feed_callback(dp, bot, "sched_mode:weekly", 1002)

    assert session_fake.answered[-1]["text"] == "Только для владельца"
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_biweekly_add_asks_week_type(
    dp, bot, session_fake, monkeypatch
) -> None:
    """В режиме «две недели» между днём и предметом выбирается тип недели."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return BIWEEKLY_STATUS

    async def fake_add(
        telegram_user_id: int, weekday: int, subject: str, week_type: str = "every"
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return [
            {
                "id": 5,
                "weekday": 1,
                "subject": "Физика",
                "week_type": "even",
            }
        ]

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:start", 1001)
    assert session_fake.edits[-1]["text"] == "Выберите день недели:"

    await feed_callback(dp, bot, "sched_day:1", 1001)
    assert session_fake.edits[-1]["text"] == (
        "День: Вторник. На какой неделе проходит предмет?"
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == [
        "sched_wtype:every",
        "sched_wtype:odd",
        "sched_wtype:even",
        "sched_add:cancel",
    ]
    # Название предмета ещё не спрашиваем: сначала тип недели. Но состояние
    # уже стоит, иначе текст на этом шаге ушёл бы в разбор ДЗ.
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_week_type.state

    await feed_callback(dp, bot, "sched_wtype:even", 1001)
    assert session_fake.edits[-1]["text"] == (
        "День: Вторник (чётная). Напишите название предмета:"
    )
    assert _buttons(session_fake.edits[-1]["reply_markup"]) == ["sched_add:cancel"]
    assert await _state(dp, bot, 1001) == ScheduleStates.waiting_for_subject.state
    assert (await _data(dp, bot, 1001))["week_type"] == "even"

    await feed_message(dp, bot, "  Физика  ", 1001)

    assert added == [(1001, 1, "Физика", "even")]
    sent = session_fake.sent[-1]
    assert sent["text"].startswith("Предмет добавлен в расписание.")
    # Шапка режима не пропала после добавления слота.
    assert "📅 Режим: 2 недели (сейчас нечётная)" in sent["text"]
    assert "• Физика (чёт)" in sent["text"]
    assert await _state(dp, bot, 1001) is None


@pytest.mark.anyio
async def test_weekly_add_goes_straight_to_subject_with_every(
    dp, bot, session_fake, monkeypatch
) -> None:
    """В режиме одной недели тип недели не спрашиваем: слот всегда every."""
    added: list[tuple] = []

    async def fake_status(telegram_user_id: int) -> dict:
        return GROUP_STATUS

    async def fake_add(
        telegram_user_id: int, weekday: int, subject: str, week_type: str = "every"
    ) -> dict:
        added.append((telegram_user_id, weekday, subject, week_type))
        return {"id": 5, "weekday": weekday, "subject": subject, "week_type": week_type}

    async def fake_schedule(telegram_user_id: int) -> list[dict]:
        return []

    _patch(
        monkeypatch,
        get_my_group=fake_status,
        add_schedule_entry=fake_add,
        list_schedule=fake_schedule,
    )

    await feed_callback(dp, bot, "sched_add:start", 1001)
    await feed_callback(dp, bot, "sched_day:4", 1001)

    assert session_fake.edits[-1]["text"] == (
        "День: Пятница. Напишите название предмета:"
    )
    assert (await _data(dp, bot, 1001))["week_type"] == "every"

    await feed_message(dp, bot, "История", 1001)

    assert added == [(1001, 4, "История", "every")]


@pytest.mark.anyio
async def test_week_type_without_selected_day_asks_to_restart(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Кнопка типа недели без выбранного дня (FSM пересоздан) — просьба заново."""
    await feed_callback(dp, bot, "sched_wtype:odd", 1001)

    assert "Откройте /schedule заново" in session_fake.answered[-1]["text"]
    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.edits == []


@pytest.mark.anyio
async def test_parity_switch_400_shows_error_alert(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_mode(*args, **kwargs) -> dict:
        raise ApiError(400, "Current week parity is required for biweekly")

    _patch(monkeypatch, set_schedule_mode=fake_mode)

    await feed_callback(dp, bot, "sched_parity:odd", 1001)

    assert session_fake.answered[-1]["show_alert"] is True
    assert session_fake.answered[-1]["text"] == "Что-то пошло не так. Попробуйте позже."
    assert session_fake.edits == []
