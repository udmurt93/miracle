"""Unit-тесты гибких уведомлений о дедлайнах (Шаг 24.1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud, notifications
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Completion, NotificationSettings, User
from backend.app.schemas import NotificationSettingsUpdateRequest

UTC = timezone.utc
TRIGGER = date(2026, 1, 10)  # суббота


def _parsed(
    subject: str = "Математика",
    description: str = "№1",
    deadline: date | None = None,
) -> ParsedHomework:
    return ParsedHomework(
        subject=subject,
        description=description,
        deadline=deadline,
        needs_clarification=False,
        clarification_question=None,
    )


def _group(session: Session, tg: int = 42):
    group, owner = crud.create_group(session, owner_telegram_user_id=tg)
    return group, owner


def _settings(session: Session, user: User, **overrides) -> NotificationSettings:
    values = {
        "user_id": user.id,
        "enabled": True,
        "notify_time": "19:00",
        "lead_days": 1,
        "include_overdue": True,
        "timezone_offset_minutes": 180,
        "timezone_is_manual": False,
        "last_notified_date": None,
    }
    values.update(overrides)
    row = NotificationSettings(**values)
    session.add(row)
    session.flush()
    return row


def _homework(
    session: Session,
    group,
    user: User,
    deadline: date | None,
    *,
    subject: str = "Математика",
    description: str = "№1",
    personal_user_id: int | None = None,
    created_at: datetime | None = None,
    from_schedule: bool = False,
):
    item = crud.create_homework(
        session,
        group,
        user,
        _parsed(subject=subject, description=description, deadline=deadline),
        "текст",
        deadline_from_schedule=from_schedule,
        personal_user_id=personal_user_id,
    )
    if created_at is not None:
        item.created_at = created_at
        session.flush()
    return item


def _now(hour: int, minute: int = 0, day: date = TRIGGER) -> datetime:
    """UTC-момент для локального времени `hour:minute` при смещении +180."""
    return datetime(
        day.year, day.month, day.day, hour, minute, tzinfo=UTC
    ) - timedelta(minutes=180)


# --- валидация схемы ---


@pytest.mark.parametrize("value", ["08:30", "00:00", "23:59"])
def test_notify_time_accepts_hh_mm(value: str) -> None:
    payload = NotificationSettingsUpdateRequest(notify_time=value)
    assert payload.notify_time == value


@pytest.mark.parametrize("value", ["25:00", "9:00", "24:00", "12:60", "1200", ""])
def test_notify_time_rejects_invalid(value: str) -> None:
    with pytest.raises(ValidationError):
        NotificationSettingsUpdateRequest(notify_time=value)


@pytest.mark.parametrize("value", [0, 1, 7, 30])
def test_lead_days_accepts_range(value: int) -> None:
    payload = NotificationSettingsUpdateRequest(lead_days=value)
    assert payload.lead_days == value


@pytest.mark.parametrize("value", [-1, 31])
def test_lead_days_rejects_out_of_range(value) -> None:
    with pytest.raises(ValidationError):
        NotificationSettingsUpdateRequest(lead_days=value)


@pytest.mark.parametrize("offset", [-720, 0, 180, 840])
def test_timezone_offset_bounds_accept(offset: int) -> None:
    payload = NotificationSettingsUpdateRequest(timezone_offset_minutes=offset)
    assert payload.timezone_offset_minutes == offset


@pytest.mark.parametrize("offset", [-721, 841])
def test_timezone_offset_bounds_reject(offset: int) -> None:
    with pytest.raises(ValidationError):
        NotificationSettingsUpdateRequest(timezone_offset_minutes=offset)


# --- окно срабатывания и часовые пояса ---


def test_timezone_decides_when_summary_fires(session: Session) -> None:
    group, user_moscow = _group(session, 42)
    joined = crud.join_group_by_code(session, group.invite_code, 99, "Борис")
    assert joined is not None
    user_novosibirsk = session.scalar(
        select(User).where(User.telegram_user_id == 99)
    )
    assert user_novosibirsk is not None

    _settings(session, user_moscow, timezone_offset_minutes=180)
    _settings(session, user_novosibirsk, timezone_offset_minutes=420)
    _homework(session, group, user_moscow, TRIGGER + timedelta(days=1))
    _homework(session, group, user_moscow, TRIGGER + timedelta(days=1))

    # 19:00 по Москве = 16:00 UTC. Новосибирск в этот момент — 23:00, тишина.
    due = notifications.collect_due_notifications(
        session, now_utc=datetime(2026, 1, 10, 16, 0, tzinfo=UTC)
    )
    assert [item.user_id for item in due] == [user_moscow.id]

    # 19:00 по Новосибирску = 12:00 UTC. Москва — 15:00, ещё рано.
    due = notifications.collect_due_notifications(
        session, now_utc=datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    )
    assert [item.user_id for item in due] == [user_novosibirsk.id]


def test_midnight_crossing_uses_yesterday_trigger_date(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, notify_time="23:45")
    _homework(session, group, user, TRIGGER + timedelta(days=1))

    # 00:10 следующего дня по местному времени: окно на 23:45 ещё не закрыто.
    now_utc = datetime(2026, 1, 11, 0, 10, tzinfo=UTC) - timedelta(minutes=180)
    due = notifications.collect_due_notifications(session, now_utc=now_utc)

    assert len(due) == 1
    assert due[0].local_date == TRIGGER


def test_window_is_sixty_minutes(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, timezone_offset_minutes=0)
    _homework(session, group, user, TRIGGER + timedelta(days=1))

    inside = notifications.collect_due_notifications(
        session, now_utc=datetime(2026, 1, 10, 19, 59, tzinfo=UTC)
    )
    assert len(inside) == 1

    outside = notifications.collect_due_notifications(
        session, now_utc=datetime(2026, 1, 10, 20, 0, tzinfo=UTC)
    )
    assert outside == []


def test_mark_sent_prevents_duplicate_summary(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user)
    _homework(session, group, user, TRIGGER + timedelta(days=1))
    now = _now(19)

    assert len(notifications.collect_due_notifications(session, now_utc=now)) == 1

    notifications.mark_notification_sent(
        session, user_id=user.id, local_date=TRIGGER
    )
    session.commit()

    assert notifications.collect_due_notifications(session, now_utc=now) == []


def test_disabled_user_is_skipped(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, enabled=False)
    _homework(session, group, user, TRIGGER + timedelta(days=1))

    assert notifications.collect_due_notifications(
        session, now_utc=_now(19)
    ) == []


# --- гибкие горизонты, просрочка и тишина ---


def test_daily_window_and_overdue(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, lead_days=3, include_overdue=True)

    overdue = _homework(session, group, user, TRIGGER - timedelta(days=2))
    today = _homework(session, group, user, TRIGGER)
    tomorrow = _homework(session, group, user, TRIGGER + timedelta(days=1))
    in_two = _homework(session, group, user, TRIGGER + timedelta(days=2))
    in_three = _homework(session, group, user, TRIGGER + timedelta(days=3))
    # Дальше окна lead_days задание не попадает в сводку.
    _homework(session, group, user, TRIGGER + timedelta(days=4))
    # Без срока и выполненное задание в сводку не попадают.
    _homework(session, group, user, None)
    done = _homework(session, group, user, TRIGGER + timedelta(days=1))
    session.add(Completion(homework_item_id=done.id, user_id=user.id))
    session.flush()

    due = notifications.collect_due_notifications(session, now_utc=_now(19))

    assert len(due) == 1
    summary = due[0]
    assert summary.lead_days == 3
    assert [item.id for item in summary.overdue] == [overdue.id]
    assert [bucket.days_before for bucket in summary.upcoming] == [0, 1, 2, 3]
    by_day = {bucket.days_before: bucket for bucket in summary.upcoming}
    assert [item.id for item in by_day[0].items] == [today.id]
    assert [item.id for item in by_day[1].items] == [tomorrow.id]
    assert [item.id for item in by_day[2].items] == [in_two.id]
    assert [item.id for item in by_day[3].items] == [in_three.id]
    assert by_day[3].target_date == TRIGGER + timedelta(days=3)


def test_overdue_can_be_disabled(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, lead_days=0, include_overdue=False)
    _homework(session, group, user, TRIGGER - timedelta(days=1))
    _homework(session, group, user, TRIGGER)

    due = notifications.collect_due_notifications(session, now_utc=_now(19))

    assert len(due) == 1
    assert due[0].overdue == []
    assert [bucket.days_before for bucket in due[0].upcoming] == [0]


def test_user_is_silent_when_nothing_matches(session: Session) -> None:
    group, user = _group(session)
    _settings(session, user, lead_days=1, include_overdue=False)
    _homework(session, group, user, TRIGGER + timedelta(days=5))

    assert notifications.collect_due_notifications(
        session, now_utc=_now(19)
    ) == []


def test_user_without_settings_row_uses_defaults(session: Session) -> None:
    group, user = _group(session)
    _homework(session, group, user, TRIGGER + timedelta(days=1))

    due = notifications.collect_due_notifications(session, now_utc=_now(19))

    assert len(due) == 1
    assert due[0].timezone_offset_minutes == 180
    assert due[0].lead_days == 1
    assert [bucket.days_before for bucket in due[0].upcoming] == [1]


# --- изоляция личных заданий и личное расписание ---


def test_personal_homework_isolation(session: Session) -> None:
    group, owner = _group(session, 42)
    joined = crud.join_group_by_code(session, group.invite_code, 99, "Борис")
    assert joined is not None
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None

    group_task = _homework(session, group, owner, TRIGGER + timedelta(days=1))
    owner_personal = _homework(
        session,
        group,
        owner,
        TRIGGER + timedelta(days=1),
        personal_user_id=owner.id,
    )
    member_personal = _homework(
        session,
        group,
        member,
        TRIGGER + timedelta(days=1),
        personal_user_id=member.id,
    )

    due = notifications.collect_due_notifications(session, now_utc=_now(19))
    by_user = {summary.user_id: summary for summary in due}

    owner_ids = [item.id for item in by_user[owner.id].upcoming[0].items]
    member_ids = [item.id for item in by_user[member.id].upcoming[0].items]

    assert set(owner_ids) == {group_task.id, owner_personal.id}
    assert set(member_ids) == {group_task.id, member_personal.id}
    # Чужое личное задание не видно никому, кроме владельца.
    assert member_personal.id not in owner_ids
    assert owner_personal.id not in member_ids
    owner_item = next(
        item for item in by_user[owner.id].upcoming[0].items
        if item.id == owner_personal.id
    )
    assert owner_item.is_personal is True


def test_personal_schedule_changes_floating_deadline(session: Session) -> None:
    group, owner = _group(session, 42)
    joined = crud.join_group_by_code(session, group.invite_code, 99, "Борис")
    assert joined is not None
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None

    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None
    # Общее расписание — среда, личное у Бориса — понедельник.
    crud.upsert_schedule_entry(session, group.id, 2, subject.id)
    crud.upsert_schedule_entry(session, group.id, 0, subject.id, user_id=member.id)

    # Задание создано в понедельник 2026-01-05. Общий срок — среда 01-07
    # (просрочка), личный — следующий понедельник 01-12.
    _homework(
        session,
        group,
        owner,
        None,
        from_schedule=True,
        created_at=datetime(2026, 1, 5, 10, 0),
    )

    _settings(session, owner, lead_days=1, include_overdue=True)
    _settings(
        session,
        member,
        lead_days=2,
        include_overdue=False,
    )

    due = notifications.collect_due_notifications(session, now_utc=_now(19))
    by_user = {summary.user_id: summary for summary in due}

    assert [item.deadline for item in by_user[owner.id].overdue] == [
        date(2026, 1, 7)
    ]
    assert [bucket.days_before for bucket in by_user[member.id].upcoming] == [2]
    assert by_user[member.id].upcoming[0].target_date == date(2026, 1, 12)


# --- CRUD настроек ---


def test_update_settings_applies_only_provided_fields(session: Session) -> None:
    _group(session, 42)
    user = session.scalar(select(User).where(User.telegram_user_id == 42))
    assert user is not None

    row = notifications.update_notification_settings(
        session,
        user.id,
        NotificationSettingsUpdateRequest(
            enabled=False, notify_time="08:30", lead_days=3
        ),
    )

    assert row.enabled is False
    assert row.notify_time == "08:30"
    assert row.lead_days == 3
    # Не переданные поля остались дефолтными.
    assert row.include_overdue is True
    assert row.timezone_offset_minutes == 180


def test_manual_timezone_flag_and_auto_sync(session: Session) -> None:
    _group(session, 42)
    user = session.scalar(select(User).where(User.telegram_user_id == 42))
    assert user is not None

    # Автосинхронизация меняет пояс, пока он не ручной.
    row = notifications.update_notification_settings(
        session,
        user.id,
        NotificationSettingsUpdateRequest(auto_timezone_offset_minutes=120),
    )
    assert row.timezone_offset_minutes == 120
    assert row.timezone_is_manual is False

    # Ручная установка закрепляет пояс.
    row = notifications.update_notification_settings(
        session,
        user.id,
        NotificationSettingsUpdateRequest(timezone_offset_minutes=300),
    )
    assert row.timezone_offset_minutes == 300
    assert row.timezone_is_manual is True

    # Авто больше не перетирает ручной пояс.
    row = notifications.update_notification_settings(
        session,
        user.id,
        NotificationSettingsUpdateRequest(auto_timezone_offset_minutes=60),
    )
    assert row.timezone_offset_minutes == 300
    assert row.timezone_is_manual is True


def test_mark_sent_creates_row_for_user_without_settings(session: Session) -> None:
    _group(session, 42)
    user = session.scalar(select(User).where(User.telegram_user_id == 42))
    assert user is not None

    notifications.mark_notification_sent(
        session, user_id=user.id, local_date=TRIGGER
    )
    session.commit()

    row = session.get(NotificationSettings, user.id)
    assert row is not None
    assert row.last_notified_date == TRIGGER
    assert row.enabled is True
