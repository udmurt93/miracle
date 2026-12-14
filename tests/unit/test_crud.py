from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import (
    Attachment,
    Completion,
    Group,
    HomeworkItem,
    ScheduleEntry,
    Subject,
    User,
)


def _parsed(
    subject: str | None = "Математика",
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


# --- группы, инвайт-коды, права ---


def test_create_group_makes_owner_can_post_and_unique_code(session: Session) -> None:
    group, owner = crud.create_group(session, owner_telegram_user_id=42, owner_full_name="Иван")

    assert group.id is not None
    assert group.owner_user_id == owner.id
    assert group.invite_code
    assert len(group.invite_code) == crud.INVITE_CODE_LENGTH
    assert group.posting_policy == crud.POSTING_POLICY_OWNER_ONLY
    assert owner.group_id == group.id
    assert owner.can_post is True

    second_group, _ = crud.create_group(session, owner_telegram_user_id=43)
    assert second_group.invite_code != group.invite_code


def test_join_group_by_code_success_sets_membership(session: Session) -> None:
    group, owner = crud.create_group(session, owner_telegram_user_id=42)

    joined = crud.join_group_by_code(session, group.invite_code, 99, "Пётр")

    assert joined is not None and joined.id == group.id
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None
    assert member.group_id == group.id
    # Политика по умолчанию owner_only: новый участник публиковать не может.
    assert member.can_post is False
    assert owner.can_post is True


def test_join_group_by_code_unknown_returns_none(session: Session) -> None:
    assert crud.join_group_by_code(session, "NOPE123", 99) is None
    assert session.scalar(select(func.count()).select_from(User)) == 0


def test_join_group_replaces_previous_membership(session: Session) -> None:
    group_a, _ = crud.create_group(session, owner_telegram_user_id=1)
    group_b, _ = crud.create_group(session, owner_telegram_user_id=2)

    crud.join_group_by_code(session, group_a.invite_code, 99, "Пётр")
    crud.join_group_by_code(session, group_b.invite_code, 99, "Пётр")

    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None
    assert member.group_id == group_b.id


def test_user_can_post_owner_true_regardless_of_flag(session: Session) -> None:
    _group, owner = crud.create_group(session, owner_telegram_user_id=42)

    owner.can_post = False
    session.flush()

    assert crud.user_can_post(session, owner) is True


def test_user_can_post_uses_flag_for_non_owner(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None

    assert crud.user_can_post(session, member) is False

    member.can_post = True
    session.flush()
    assert crud.user_can_post(session, member) is True


def test_user_can_post_false_without_group(session: Session) -> None:
    user = crud.get_or_create_bare_user(session, 42, "Иван")
    assert crud.user_can_post(session, user) is False


def test_set_member_can_post_updates_member(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")

    assert crud.set_member_can_post(session, group.id, 99, True) is True
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None and member.can_post is True

    # Участника нет в группе / нет вовсе → False.
    assert crud.set_member_can_post(session, group.id, 100500, True) is False


def test_leave_group_clears_membership_and_permission(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")
    crud.set_member_can_post(session, group.id, 99, True)
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None and member.can_post is True

    assert crud.leave_group(session, 99) is True

    assert member.group_id is None
    assert member.can_post is False


def test_leave_group_owner_transfers_ownership_to_member(session: Session) -> None:
    """Выход владельца передаёт группу случайному участнику, а не оставляет её сиротой."""
    group, owner = crud.create_group(session, owner_telegram_user_id=42)
    group_id = group.id
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")
    crud.join_group_by_code(session, group.invite_code, 100, "Аня")

    assert crud.leave_group(session, 42) is True

    assert owner.group_id is None
    assert owner.can_post is False

    surviving = session.get(Group, group_id)
    assert surviving is not None
    assert surviving.owner_user_id != owner.id
    new_owner = session.get(User, surviving.owner_user_id)
    assert new_owner is not None
    assert new_owner.group_id == group_id
    assert new_owner.can_post is True


def test_leave_group_last_owner_deletes_group_with_data(session: Session) -> None:
    """Последний участник — владелец: группа удаляется вместе с данными."""
    group, owner = crud.create_group(session, owner_telegram_user_id=42)
    group_id = group.id
    subject = crud.get_or_create_subject(session, group, "Математика")
    session.add(
        ScheduleEntry(
            group_id=group_id,
            user_id=None,
            weekday=0,
            subject_id=subject.id,
            week_type="every",
        )
    )
    session.flush()

    assert crud.leave_group(session, 42) is True

    assert owner.group_id is None
    assert owner.can_post is False
    assert session.get(Group, group_id) is None
    assert session.scalars(select(Subject).where(Subject.group_id == group_id)).all() == []
    assert (
        session.scalars(
            select(ScheduleEntry).where(ScheduleEntry.group_id == group_id)
        ).all()
        == []
    )


def test_leave_group_returns_false_when_not_in_group(session: Session) -> None:
    crud.get_or_create_bare_user(session, 42, "Иван")

    # Юзер без группы.
    assert crud.leave_group(session, 42) is False
    # Юзера вовсе нет.
    assert crud.leave_group(session, 100500) is False


def test_list_group_members_puts_owner_first_then_by_created_at(
    session: Session,
) -> None:
    group, owner = crud.create_group(
        session, owner_telegram_user_id=42, owner_full_name="Иван"
    )
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")
    crud.join_group_by_code(session, group.invite_code, 100, "Аня")

    # Владелец «вступил» позже всех — порядок всё равно начинается с него.
    owner.created_at = datetime(2026, 1, 3, 10, 0)
    later = session.scalar(select(User).where(User.telegram_user_id == 99))
    earlier = session.scalar(select(User).where(User.telegram_user_id == 100))
    assert later is not None and earlier is not None
    later.created_at = datetime(2026, 1, 2, 10, 0)
    earlier.created_at = datetime(2026, 1, 1, 10, 0)
    session.flush()

    members = crud.list_group_members(session, group.id)

    assert [member.telegram_user_id for member in members] == [42, 100, 99]


def test_list_group_members_is_scoped_to_group(session: Session) -> None:
    group_a, _owner_a = crud.create_group(session, owner_telegram_user_id=1)
    group_b, _owner_b = crud.create_group(session, owner_telegram_user_id=2)
    crud.join_group_by_code(session, group_a.invite_code, 99, "Пётр")
    crud.join_group_by_code(session, group_b.invite_code, 100, "Аня")
    # Вышедший участник в составе не остаётся.
    crud.join_group_by_code(session, group_a.invite_code, 101, "Гость")
    crud.leave_group(session, 101)

    members = crud.list_group_members(session, group_a.id)

    assert [member.telegram_user_id for member in members] == [1, 99]


def test_set_posting_policy_validation(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    crud.set_posting_policy(session, group.id, crud.POSTING_POLICY_EVERYONE)
    assert group.posting_policy == crud.POSTING_POLICY_EVERYONE

    with pytest.raises(ValueError):
        crud.set_posting_policy(session, group.id, "nonsense")

    with pytest.raises(ValueError):
        crud.set_posting_policy(session, 999999, crud.POSTING_POLICY_OWNER_ONLY)


def test_grant_can_post_to_all_members(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    crud.join_group_by_code(session, group.invite_code, 99, "Пётр")
    crud.join_group_by_code(session, group.invite_code, 100, "Аня")

    crud.grant_can_post_to_all_members(session, group.id)

    members = session.scalars(
        select(User).where(User.group_id == group.id)
    ).all()
    assert {member.telegram_user_id for member in members} == {42, 99, 100}
    assert all(member.can_post for member in members)


def test_add_schedule_entry_keeps_two_lessons_of_one_subject_in_a_day(
    session: Session,
) -> None:
    """Шаг 22.1: две пары одного предмета в день — две строки, а не одна.

    Раньше добавление было идемпотентным по (weekday, subject, week_type), и
    вторую пару было невозможно сохранить: в вузе это обычное расписание
    (лекция + практика, две пары подряд).
    """
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None

    first = crud.add_schedule_entry(
        session, group.id, weekday=0, subject_id=subject.id, lesson_number=1
    )
    second = crud.add_schedule_entry(
        session, group.id, weekday=0, subject_id=subject.id, lesson_number=2
    )
    # Без деталей тоже можно: две пары, о которых больше ничего не известно.
    third = crud.add_schedule_entry(session, group.id, weekday=0, subject_id=subject.id)

    assert len({first.id, second.id, third.id}) == 3
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 3
    # `upsert_schedule_entry` оставлен как старое имя и ведёт себя так же.
    legacy = crud.upsert_schedule_entry(
        session, group.id, weekday=0, subject_id=subject.id
    )
    assert legacy.id not in {first.id, second.id, third.id}


def test_list_schedule_orders_by_weekday_then_id_and_exposes_subject_name(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    assert math is not None and physics is not None

    # Слоты без номера и времени уезжают в конец дня (NULLS LAST) и
    # сохраняют порядок добавления — по id.
    physics_slot = crud.upsert_schedule_entry(
        session, group.id, weekday=2, subject_id=physics.id
    )
    math_slot = crud.upsert_schedule_entry(
        session, group.id, weekday=2, subject_id=math.id
    )
    monday_slot = crud.upsert_schedule_entry(
        session, group.id, weekday=0, subject_id=math.id
    )

    entries = crud.list_schedule(session, group.id)

    assert [entry.id for entry in entries] == [
        monday_slot.id,
        physics_slot.id,
        math_slot.id,
    ]
    # Связанный предмет доступен у возвращённых записей.
    assert [entry.subject.name for entry in entries] == [
        "Математика",
        "Физика",
        "Математика",
    ]


def test_delete_schedule_entry_removes_own_slot(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None
    entry = crud.upsert_schedule_entry(
        session, group.id, weekday=1, subject_id=subject.id
    )

    assert crud.delete_schedule_entry(session, group.id, entry.id) is True
    assert crud.list_schedule(session, group.id) == []
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 0


def test_delete_schedule_entry_rejects_unknown_id_and_foreign_group(
    session: Session,
) -> None:
    group_a, _owner_a = crud.create_group(session, owner_telegram_user_id=1)
    group_b, _owner_b = crud.create_group(session, owner_telegram_user_id=2)
    subject_b = crud.get_or_create_subject(session, group_b, "Математика")
    assert subject_b is not None
    foreign = crud.upsert_schedule_entry(
        session, group_b.id, weekday=0, subject_id=subject_b.id
    )

    # Слот другой группы: id известен, но group_id не совпадает.
    assert crud.delete_schedule_entry(session, group_a.id, foreign.id) is False
    assert crud.delete_schedule_entry(session, group_a.id, 999_999) is False

    # Чужой слот остался на месте.
    assert [entry.id for entry in crud.list_schedule(session, group_b.id)] == [
        foreign.id
    ]


# --- дедлайн по расписанию (Шаг 10.2) ---

# 2026-10-12 — понедельник (weekday 0): ожидания ниже читаются без арифметики.
MONDAY = date(2026, 10, 12)


def _subject_with_slots(
    session: Session, group: Group, name: str, weekdays: list[int]
) -> Subject:
    subject = crud.get_or_create_subject(session, group, name)
    assert subject is not None
    for weekday in weekdays:
        crud.upsert_schedule_entry(session, group.id, weekday, subject.id)
    return subject


def test_get_next_lesson_date_finds_slot_later_in_same_week(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    # Четверг (weekday 3) — после понедельника, но ещё в этой же неделе.
    math = _subject_with_slots(session, group, "Математика", [3])

    assert crud.get_next_lesson_date(session, group.id, math.id, MONDAY) == date(
        2026, 10, 15
    )


def test_get_next_lesson_date_picks_nearest_among_several_slots(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    # Пятница добавлена раньше среды — порядок слотов в БД не должен влиять
    # на выбор: ближайшее занятие это среда (weekday 2).
    math = _subject_with_slots(session, group, "Математика", [4, 2])

    assert crud.get_next_lesson_date(session, group.id, math.id, MONDAY) == date(
        2026, 10, 14
    )


def test_get_next_lesson_date_crosses_week_boundary(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    # 2026-10-16 — пятница; единственный слот по понедельникам, то есть
    # занятие уже на следующей неделе.
    math = _subject_with_slots(session, group, "Математика", [0])

    assert crud.get_next_lesson_date(
        session, group.id, math.id, date(2026, 10, 16)
    ) == date(2026, 10, 19)


def test_get_next_lesson_date_skips_today_and_returns_next_week(
    session: Session,
) -> None:
    """Единственный слот совпадает с днём недели after_date → через 7 дней."""
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    math = _subject_with_slots(session, group, "Математика", [MONDAY.weekday()])

    result = crud.get_next_lesson_date(session, group.id, math.id, MONDAY)

    assert result == date(2026, 10, 19)
    assert result != MONDAY


def test_get_next_lesson_date_returns_none_without_matching_slots(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    math = crud.get_or_create_subject(session, group, "Математика")
    other_group, _owner_b = crud.create_group(session, owner_telegram_user_id=7)
    physics = _subject_with_slots(session, group, "Физика", [1, 3])
    foreign_math = _subject_with_slots(session, other_group, "Математика", [2])
    assert math is not None and physics is not None and foreign_math is not None

    # У предмета слотов нет вовсе.
    assert crud.get_next_lesson_date(session, group.id, math.id, MONDAY) is None
    # Слоты есть только у другого предмета этой же группы.
    assert crud.get_next_lesson_date(session, group.id, physics.id, MONDAY) == date(
        2026, 10, 13
    )
    # Слот лежит в расписании ДРУГОЙ группы, хотя предмет называется так же.
    assert (
        crud.get_next_lesson_date(session, group.id, foreign_math.id, MONDAY)
        is None
    )
    # Слот другой группы не виден и по своей группе с чужим subject_id.
    assert (
        crud.get_next_lesson_date(session, other_group.id, math.id, MONDAY)
        is None
    )


def test_get_next_lesson_date_defaults_to_today(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    tomorrow = date.today() + timedelta(days=1)
    math = _subject_with_slots(session, group, "Математика", [tomorrow.weekday()])

    assert crud.get_next_lesson_date(session, group.id, math.id) == tomorrow


# --- режимы расписания, чётность недель и типы недель слотов (Шаг 13.1) ---

# MONDAY (2026-10-12) — понедельник НЕЧЁТНОЙ недели, если он же и якорь.
ODD_MONDAY = MONDAY
EVEN_MONDAY = MONDAY + timedelta(days=7)


def test_get_week_parity_counts_weeks_from_anchor() -> None:
    assert crud.get_week_parity(ODD_MONDAY, ODD_MONDAY) == crud.WEEK_TYPE_ODD
    assert (
        crud.get_week_parity(ODD_MONDAY + timedelta(days=7), ODD_MONDAY)
        == crud.WEEK_TYPE_EVEN
    )
    assert (
        crud.get_week_parity(ODD_MONDAY + timedelta(days=14), ODD_MONDAY)
        == crud.WEEK_TYPE_ODD
    )
    # Неделя ДО якоря — чётная (чередование симметрично в обе стороны).
    assert (
        crud.get_week_parity(ODD_MONDAY - timedelta(days=7), ODD_MONDAY)
        == crud.WEEK_TYPE_EVEN
    )


def test_get_week_parity_uses_whole_week_of_any_day() -> None:
    # Любой день внутри недели даёт чётность её понедельника.
    for offset in range(1, 7):
        assert (
            crud.get_week_parity(ODD_MONDAY + timedelta(days=offset), ODD_MONDAY)
            == crud.WEEK_TYPE_ODD
        )
        assert (
            crud.get_week_parity(EVEN_MONDAY + timedelta(days=offset), ODD_MONDAY)
            == crud.WEEK_TYPE_EVEN
        )
    # Якорь не обязан быть понедельником: его неделя всё равно считается
    # целиком, поэтому среда того же понедельника даёт тот же ответ.
    assert (
        crud.get_week_parity(ODD_MONDAY, ODD_MONDAY + timedelta(days=2))
        == crud.WEEK_TYPE_ODD
    )


def test_new_group_is_weekly_without_anchor(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    assert group.schedule_mode == crud.SCHEDULE_MODE_WEEKLY
    assert group.parity_anchor is None


def test_set_group_schedule_mode_biweekly_anchors_odd_week(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    # Сегодня среда нечётной недели → якорь = понедельник этой недели.
    crud.set_group_schedule_mode(
        session,
        group,
        crud.SCHEDULE_MODE_BIWEEKLY,
        current_week_parity=crud.WEEK_TYPE_ODD,
        today=ODD_MONDAY + timedelta(days=2),
    )

    assert group.schedule_mode == crud.SCHEDULE_MODE_BIWEEKLY
    assert group.parity_anchor == ODD_MONDAY


def test_set_group_schedule_mode_biweekly_anchors_even_week_one_back(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    # Сегодня чётная неделя → якорь (понедельник НЕЧЁТНОЙ) на неделю раньше.
    crud.set_group_schedule_mode(
        session,
        group,
        crud.SCHEDULE_MODE_BIWEEKLY,
        current_week_parity=crud.WEEK_TYPE_EVEN,
        today=EVEN_MONDAY,
    )

    assert group.parity_anchor == ODD_MONDAY
    assert crud.get_week_parity(EVEN_MONDAY, group.parity_anchor) == crud.WEEK_TYPE_EVEN
    assert crud.get_week_parity(ODD_MONDAY, group.parity_anchor) == crud.WEEK_TYPE_ODD


def test_set_group_schedule_mode_keeps_slots_and_anchor_on_weekly(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = _subject_with_slots(session, group, "Физкультура", [0])
    crud.upsert_schedule_entry(
        session, group.id, weekday=0, subject_id=subject.id, week_type=crud.WEEK_TYPE_ODD
    )
    crud.set_group_schedule_mode(
        session, group, crud.SCHEDULE_MODE_BIWEEKLY, current_week_parity="odd", today=MONDAY
    )

    crud.set_group_schedule_mode(session, group, crud.SCHEDULE_MODE_WEEKLY)

    assert group.schedule_mode == crud.SCHEDULE_MODE_WEEKLY
    # Возврат в biweekly не должен требовать повторного ввода чётности.
    assert group.parity_anchor == MONDAY
    # Слоты не удаляются: расписание — данные группы, а не режима.
    assert len(crud.list_schedule(session, group.id)) == 2

    crud.set_group_schedule_mode(session, group, crud.SCHEDULE_MODE_BIWEEKLY)

    assert group.schedule_mode == crud.SCHEDULE_MODE_BIWEEKLY
    assert group.parity_anchor == MONDAY


def test_set_group_schedule_mode_validation(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    with pytest.raises(ValueError):
        crud.set_group_schedule_mode(session, group, "monthly")

    with pytest.raises(ValueError):
        crud.set_group_schedule_mode(
            session, group, crud.SCHEDULE_MODE_BIWEEKLY, current_week_parity="whatever"
        )

    # biweekly без якоря и без «какая неделя сейчас» не включается.
    with pytest.raises(ValueError):
        crud.set_group_schedule_mode(session, group, crud.SCHEDULE_MODE_BIWEEKLY)

    # Ни одна из неудачных попыток не изменила группу.
    assert group.schedule_mode == crud.SCHEDULE_MODE_WEEKLY
    assert group.parity_anchor is None


def test_upsert_schedule_entry_week_types_are_independent(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None

    every = crud.upsert_schedule_entry(session, group.id, 0, subject.id)
    odd = crud.upsert_schedule_entry(
        session, group.id, 0, subject.id, week_type=crud.WEEK_TYPE_ODD
    )
    even = crud.upsert_schedule_entry(
        session, group.id, 0, subject.id, week_type=crud.WEEK_TYPE_EVEN
    )

    # Один предмет в один день недели на разных неделях — разные слоты.
    assert len({every.id, odd.id, even.id}) == 3
    assert every.week_type == crud.WEEK_TYPE_EVERY  # значение по умолчанию
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 3

    # Шаг 22.1: повтор не схлопывается — добавляется ещё один слот того же
    # типа недели (например, вторая пара той же физкультуры в тот же день).
    repeated = crud.add_schedule_entry(
        session, group.id, 0, subject.id, week_type=crud.WEEK_TYPE_ODD
    )
    assert repeated.id != odd.id
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 4


def test_upsert_schedule_entry_rejects_unknown_week_type(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None

    with pytest.raises(ValueError):
        crud.upsert_schedule_entry(session, group.id, 0, subject.id, week_type="sometimes")

    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 0


def test_list_schedule_orders_by_lesson_number_and_time(session: Session) -> None:
    """Шаг 22.1: пары дня идут хронологически, NULL — в конец дня."""
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    chemistry = crud.get_or_create_subject(session, group, "Химия")
    assert math is not None and physics is not None and chemistry is not None

    # Добавлены в обратном порядке: сортировка по деталям пары, а не по id.
    third = crud.add_schedule_entry(
        session, group.id, 1, math.id, lesson_number=3, lesson_time="12:20"
    )
    first = crud.add_schedule_entry(
        session, group.id, 1, physics.id, lesson_number=1, lesson_time="08:00"
    )
    # Время без номера: такие слоты идут после нумерованных.
    time_only = crud.add_schedule_entry(
        session, group.id, 1, chemistry.id, lesson_time="09:45"
    )
    bare = crud.add_schedule_entry(session, group.id, 1, math.id)
    # Другой день всегда ниже, даже с самым ранним номером.
    other_day = crud.add_schedule_entry(
        session, group.id, 2, math.id, lesson_number=1
    )

    entries = crud.list_schedule(session, group.id)

    assert [entry.id for entry in entries] == [
        first.id,
        third.id,
        time_only.id,
        bare.id,
        other_day.id,
    ]


def _biweekly_group(
    session: Session,
    current_week_parity: str = crud.WEEK_TYPE_ODD,
    today: date = MONDAY,
) -> Group:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    crud.set_group_schedule_mode(
        session,
        group,
        crud.SCHEDULE_MODE_BIWEEKLY,
        current_week_parity=current_week_parity,
        today=today,
    )
    return group


def test_get_next_lesson_date_biweekly_skips_current_week_for_even_slot(
    session: Session,
) -> None:
    # Текущая неделя (относительно MONDAY) — нечётная.
    group = _biweekly_group(session)
    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None
    crud.upsert_schedule_entry(
        session,
        group.id,
        weekday=1,
        subject_id=subject.id,
        week_type=crud.WEEK_TYPE_EVEN,
    )

    # Вторник нечётной недели не подходит, ближайший вторник чётной — через 8 дней.
    assert crud.get_next_lesson_date(
        session, group.id, subject.id, MONDAY
    ) == MONDAY + timedelta(days=8)


def test_get_next_lesson_date_biweekly_needs_the_second_week_of_the_cycle(
    session: Session,
) -> None:
    group = _biweekly_group(session)
    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None
    crud.upsert_schedule_entry(
        session,
        group.id,
        weekday=MONDAY.weekday(),
        subject_id=subject.id,
        week_type=crud.WEEK_TYPE_EVEN,
    )

    # От понедельника ЧЁТНОЙ недели следующий чётный понедельник — только
    # через полный цикл (14 дней): горизонт 7 дней его бы не нашёл.
    assert crud.get_next_lesson_date(
        session, group.id, subject.id, EVEN_MONDAY
    ) == EVEN_MONDAY + timedelta(days=14)


def test_get_next_lesson_date_biweekly_every_slot_matches_any_week(
    session: Session,
) -> None:
    group = _biweekly_group(session)
    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None
    crud.upsert_schedule_entry(
        session, group.id, weekday=3, subject_id=subject.id
    )

    # «every»-слот работает и в нечётную, и в чётную неделю.
    assert crud.get_next_lesson_date(
        session, group.id, subject.id, MONDAY
    ) == MONDAY + timedelta(days=3)
    assert crud.get_next_lesson_date(
        session, group.id, subject.id, EVEN_MONDAY
    ) == EVEN_MONDAY + timedelta(days=3)


def test_get_next_lesson_date_weekly_ignores_parity_slots(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None
    crud.upsert_schedule_entry(
        session,
        group.id,
        weekday=0,
        subject_id=subject.id,
        week_type=crud.WEEK_TYPE_ODD,
    )
    crud.upsert_schedule_entry(
        session,
        group.id,
        weekday=2,
        subject_id=subject.id,
        week_type=crud.WEEK_TYPE_EVEN,
    )

    # В еженедельном режиме слоты odd/even не срабатывают вовсе.
    assert crud.get_next_lesson_date(session, group.id, subject.id, MONDAY) is None

    # «every» рядом с ними работает как раньше.
    crud.upsert_schedule_entry(
        session, group.id, weekday=4, subject_id=subject.id
    )

    assert crud.get_next_lesson_date(
        session, group.id, subject.id, MONDAY
    ) == MONDAY + timedelta(days=4)


def test_get_next_lesson_date_biweekly_without_anchor_falls_back_to_weekly(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    # Такого состояния не должно быть через set_group_schedule_mode, но
    # прямой апдейт в БД не должен ронять расчёт дедлайна.
    group.schedule_mode = crud.SCHEDULE_MODE_BIWEEKLY
    group.parity_anchor = None
    session.flush()

    subject = crud.get_or_create_subject(session, group, "Физкультура")
    assert subject is not None
    crud.upsert_schedule_entry(
        session,
        group.id,
        weekday=0,
        subject_id=subject.id,
        week_type=crud.WEEK_TYPE_ODD,
    )

    assert crud.get_next_lesson_date(session, group.id, subject.id, MONDAY) is None


# --- предметы и задания ---

def test_get_or_create_bare_user_is_idempotent_and_updates_name(session: Session) -> None:
    first = crud.get_or_create_bare_user(session, 42, "Иван")
    second = crud.get_or_create_bare_user(session, 42, "Иван Петров")

    assert first.id == second.id
    assert second.full_name == "Иван Петров"
    assert session.scalar(select(func.count()).select_from(User)) == 1


def test_get_or_create_subject_handles_none_and_is_idempotent(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    assert crud.get_or_create_subject(session, group, None) is None

    first = crud.get_or_create_subject(session, group, "Математика")
    second = crud.get_or_create_subject(session, group, "Математика")

    assert first is not None and second is not None
    assert first.id == second.id
    assert session.scalar(select(func.count()).select_from(Subject)) == 1


def test_same_subject_name_allowed_in_different_groups(session: Session) -> None:
    group_a, _owner_a = crud.create_group(session, owner_telegram_user_id=1)
    group_b, _owner_b = crud.create_group(session, owner_telegram_user_id=2)

    subject_a = crud.get_or_create_subject(session, group_a, "Математика")
    subject_b = crud.get_or_create_subject(session, group_b, "Математика")

    assert subject_a is not None and subject_b is not None
    assert subject_a.id != subject_b.id


def test_get_or_create_subject_matches_ignoring_case_and_spaces(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    first = crud.get_or_create_subject(session, group, "Математика")
    second = crud.get_or_create_subject(session, group, "  математика  ")

    assert first is not None and second is not None
    assert first.id == second.id
    # Возвращается написание существующего предмета, а не введённое.
    assert second.name == "Математика"
    assert session.scalar(select(func.count()).select_from(Subject)) == 1


def test_get_or_create_subject_canonicalizes_new_name(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    physics = crud.get_or_create_subject(session, group, "  физика  ")
    obzh = crud.get_or_create_subject(session, group, "ОБЖ")

    assert physics is not None and physics.name == "Физика"
    # Аббревиатура не «нормализуется» в «Обж»: трогаем только первую букву.
    assert obzh is not None and obzh.name == "ОБЖ"


def test_get_or_create_subject_keeps_different_subjects_apart(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    math = crud.get_or_create_subject(session, group, "Математика")
    analysis = crud.get_or_create_subject(session, group, "Математический анализ")

    assert math is not None and analysis is not None
    assert math.id != analysis.id
    assert session.scalar(select(func.count()).select_from(Subject)) == 2


def test_get_or_create_subject_ignores_blank_name(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)

    assert crud.get_or_create_subject(session, group, "   ") is None
    assert session.scalar(select(func.count()).select_from(Subject)) == 0


def test_create_homework_links_subject_and_author(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42, owner_full_name="Иван")

    item = crud.create_homework(
        session,
        group,
        user,
        _parsed(description="Стр. 5, №6", deadline=date(2026, 10, 2)),
        raw_text="англ стр 5 номер 6",
    )

    assert item.id is not None
    assert item.group_id == group.id
    assert item.created_by == user.id
    assert item.raw_text == "англ стр 5 номер 6"
    assert item.description == "Стр. 5, №6"
    assert item.deadline == date(2026, 10, 2)
    assert item.subject is not None
    assert item.subject.name == "Математика"


def test_create_homework_without_subject(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    item = crud.create_homework(session, group, user, _parsed(subject=None), "текст")

    assert item.subject_id is None
    assert item.subject is None


# --- вложения (Шаг 12.1) ---

ATTACHMENTS = [
    {"telegram_file_id": "photo-file-id", "file_type": "photo"},
    {"telegram_file_id": "document-file-id", "file_type": "document"},
]


def test_create_homework_without_attachments_saves_none(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    item = crud.create_homework(session, group, user, _parsed(), "текст")

    assert list(item.attachments) == []
    assert session.scalar(select(func.count()).select_from(Attachment)) == 0


def test_create_homework_saves_attachments_in_given_order(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    item = crud.create_homework(
        session, group, user, _parsed(), "текст", attachments=ATTACHMENTS
    )
    session.flush()

    # Вложения привязаны к заданию и получили id в порядке передачи.
    assert session.scalar(select(func.count()).select_from(Attachment)) == 2
    assert sorted(
        (attachment.telegram_file_id, attachment.file_type)
        for attachment in item.attachments
    ) == [("document-file-id", "document"), ("photo-file-id", "photo")]
    assert {attachment.homework_item_id for attachment in item.attachments} == {item.id}

    # Чтение из БД: порядок определяется id, то есть порядком передачи.
    reloaded = crud.get_homework_by_id(session, group.id, item.id)
    assert reloaded is not None
    assert [
        (attachment.telegram_file_id, attachment.file_type)
        for attachment in sorted(reloaded.attachments, key=lambda a: a.id)
    ] == [
        ("photo-file-id", "photo"),
        ("document-file-id", "document"),
    ]


def test_get_homework_by_id_rejects_unknown_id_and_foreign_group(
    session: Session,
) -> None:
    group_a, user_a = crud.create_group(session, owner_telegram_user_id=42)
    group_b, _user_b = crud.create_group(session, owner_telegram_user_id=43)
    item = crud.create_homework(session, group_a, user_a, _parsed(), "a")

    found = crud.get_homework_by_id(session, group_a.id, item.id)
    assert found is not None
    assert found.id == item.id
    assert found.subject is not None
    assert found.subject.name == "Математика"

    # Чужое задание неотличимо от несуществующего.
    assert crud.get_homework_by_id(session, group_b.id, item.id) is None
    assert crud.get_homework_by_id(session, group_a.id, 999999) is None


def test_list_homework_orders_by_subject_deadline_and_created_at(
    session: Session,
) -> None:
    """Порядок — предмет → дедлайн (NULLS LAST) → created_at.

    Сроки здесь фиксированные и со временем уезжают в архив, а проверяется
    именно сортировка, поэтому архив запрошен явно (include_archived=True).
    """
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    def add(description: str, subject: str | None, deadline: date | None, created: datetime):
        item = crud.create_homework(
            session, group, user, _parsed(subject=subject, description=description, deadline=deadline), description
        )
        item.created_at = created
        return item

    add("art", "Рисование", None, datetime(2026, 1, 1, 10, 0))
    add("math-late", "Математика", date(2026, 10, 5), datetime(2026, 1, 1, 11, 0))
    add("math-early", "Математика", date(2026, 10, 1), datetime(2026, 1, 1, 12, 0))
    add("math-null", "Математика", None, datetime(2026, 1, 1, 13, 0))
    add("no-subject", None, None, datetime(2026, 1, 1, 14, 0))
    session.flush()

    items = crud.list_homework(session, group.id, include_archived=True)

    # SQLite сортирует кириллицу по байтам UTF-8: «Математика» < «Рисование».
    assert [item.description for item in items] == [
        "math-early",
        "math-late",
        "math-null",
        "art",
        "no-subject",
    ]


def test_list_homework_uses_created_at_as_tiebreaker(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    second = crud.create_homework(session, group, user, _parsed(description="b"), "b")
    second.created_at = datetime(2026, 1, 2, 10, 0)
    first = crud.create_homework(session, group, user, _parsed(description="a"), "a")
    first.created_at = datetime(2026, 1, 1, 10, 0)
    session.flush()

    items = crud.list_homework(session, group.id)

    assert [item.description for item in items] == ["a", "b"]


def test_list_homework_is_scoped_to_group(session: Session) -> None:
    group_a, user_a = crud.create_group(session, owner_telegram_user_id=42)
    group_b, user_b = crud.create_group(session, owner_telegram_user_id=43)

    crud.create_homework(session, group_a, user_a, _parsed(description="a"), "a")
    crud.create_homework(session, group_b, user_b, _parsed(description="b"), "b")
    session.flush()

    items = crud.list_homework(session, group_a.id)

    assert [item.description for item in items] == ["a"]


# --- фильтр архива и поиск по заданиям (Шаг 11.1) ---

# Фиксированный «сегодня»: ожидания ниже не зависят от календаря.
FIXED_TODAY = date(2026, 10, 12)


def _add_homework(
    session: Session,
    group: Group,
    user: User,
    description: str,
    subject: str | None = "Математика",
    deadline: date | None = None,
):
    return crud.create_homework(
        session,
        group,
        user,
        _parsed(subject=subject, description=description, deadline=deadline),
        description,
    )


def test_list_homework_hides_deadlines_older_than_grace_period(
    session: Session,
) -> None:
    """По умолчанию архив скрыт; 7 дней просрочки — ещё актуально."""
    group, user = crud.create_group(session, owner_telegram_user_id=42)

    _add_homework(session, group, user, "no-deadline", deadline=None)
    _add_homework(
        session, group, user, "on-grace", deadline=FIXED_TODAY - timedelta(days=7)
    )
    _add_homework(
        session, group, user, "overdue", deadline=FIXED_TODAY - timedelta(days=8)
    )
    session.flush()

    visible = [
        item.description
        for item in crud.list_homework(session, group.id, today=FIXED_TODAY)
    ]
    assert sorted(visible) == ["no-deadline", "on-grace"]

    everything = [
        item.description
        for item in crud.list_homework(session, group.id, include_archived=True)
    ]
    assert sorted(everything) == ["no-deadline", "on-grace", "overdue"]


def test_search_homework_finds_by_description_and_subject(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Параграф 12 упр 4", subject="История")
    _add_homework(session, group, user, "Прочитать главу 3", subject="Литература")
    session.flush()

    by_description = crud.search_homework(session, group.id, "параграф")
    assert [item.description for item in by_description] == ["Параграф 12 упр 4"]

    # Название предмета тоже входит в область поиска (регистр не важен).
    by_subject = crud.search_homework(session, group.id, "ЛИТЕРАТУРА")
    assert [item.description for item in by_subject] == ["Прочитать главу 3"]


def test_search_homework_matches_other_word_form(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Параграф 5", subject="История")
    _add_homework(
        session, group, user, "Написать сочинения по картине", subject="Литература"
    )
    session.flush()

    found = crud.search_homework(session, group.id, "сочинение")

    assert [item.description for item in found] == ["Написать сочинения по картине"]


def test_search_homework_finds_typos_by_trigrams(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Параграф 12 упр 4", subject="История")
    _add_homework(session, group, user, "Сочинение по роману", subject="Литература")
    session.flush()

    # Опечатка в одном слове, второе («12») совпадает точно.
    assert [
        item.description
        for item in crud.search_homework(session, group.id, "праграф 12")
    ] == ["Параграф 12 упр 4"]

    # Чисто триграммный путь: ни одно слово не совпало точно.
    assert [
        item.description for item in crud.search_homework(session, group.id, "праграф")
    ] == ["Параграф 12 упр 4"]


def test_search_homework_includes_archived_items(session: Session) -> None:
    """Поиск не подчиняется фильтру ARCHIVED_GRACE_DAYS."""
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(
        session,
        group,
        user,
        "Параграф 12 упр 4",
        subject="История",
        deadline=date.today() - timedelta(days=30),
    )
    session.flush()

    assert crud.list_homework(session, group.id) == []
    assert [
        item.description
        for item in crud.search_homework(session, group.id, "параграф")
    ] == ["Параграф 12 упр 4"]


def test_search_homework_is_scoped_to_group(session: Session) -> None:
    group_a, user_a = crud.create_group(session, owner_telegram_user_id=42)
    group_b, user_b = crud.create_group(session, owner_telegram_user_id=43)
    _add_homework(session, group_a, user_a, "Параграф 12", subject="История")
    _add_homework(session, group_b, user_b, "Параграф 12", subject="История")
    session.flush()

    found = crud.search_homework(session, group_a.id, "параграф")

    assert [item.group_id for item in found] == [group_a.id]


def test_search_homework_orders_by_relevance_then_recency(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Параграф 3", subject="История")
    _add_homework(session, group, user, "Параграф 12 упр 4", subject="История")
    _add_homework(session, group, user, "Упражнение 12", subject="История")
    session.flush()

    found = crud.search_homework(session, group.id, "параграф 12")

    # Оба слова + фраза целиком — первым; частичные совпадения равны по очкам,
    # поэтому их порядок решает свежесть (id DESC).
    assert [item.description for item in found] == [
        "Параграф 12 упр 4",
        "Упражнение 12",
        "Параграф 3",
    ]


def test_search_homework_respects_limit(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    for index in range(3):
        _add_homework(session, group, user, f"Параграф {index}", subject="История")
    session.flush()

    assert len(crud.search_homework(session, group.id, "параграф")) == 3
    assert len(crud.search_homework(session, group.id, "параграф", limit=2)) == 2


def test_search_homework_empty_query_returns_nothing(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Параграф 12", subject="История")
    session.flush()

    assert crud.search_homework(session, group.id, "") == []
    assert crud.search_homework(session, group.id, "   ") == []


def test_search_homework_treats_yo_as_ye(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    _add_homework(session, group, user, "Повторить всё про ёжика", subject="Биология")
    session.flush()

    found = crud.search_homework(session, group.id, "ежика")

    assert [item.description for item in found] == ["Повторить всё про ёжика"]


def test_toggle_completion_toggles_back_and_forth(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    item = crud.create_homework(session, group, user, _parsed(), "текст")

    assert crud.toggle_completion(session, item.id, user.id) is True
    assert session.scalar(select(func.count()).select_from(Completion)) == 1

    assert crud.toggle_completion(session, item.id, user.id) is False
    assert session.scalar(select(func.count()).select_from(Completion)) == 0

    assert crud.toggle_completion(session, item.id, user.id) is True
    assert session.scalar(select(func.count()).select_from(Completion)) == 1


def test_get_recent_homework_for_subject_returns_empty_for_none(session: Session) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    crud.create_homework(session, group, user, _parsed(subject=None), "без предмета")
    session.flush()

    assert crud.get_recent_homework_for_subject(session, group.id, None) == []


def test_get_recent_homework_for_subject_filters_by_subject_and_group(
    session: Session,
) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    other_group, other_user = crud.create_group(session, owner_telegram_user_id=43)

    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None
    crud.create_homework(session, group, user, _parsed(description="math"), "math")
    crud.create_homework(
        session, group, user, _parsed(subject="Физика", description="physics"), "physics"
    )
    crud.create_homework(
        session, other_group, other_user, _parsed(description="other"), "other"
    )
    session.flush()

    recent = crud.get_recent_homework_for_subject(session, group.id, math.id)

    assert [item.description for item in recent] == ["math"]


def test_get_recent_homework_for_subject_respects_limit_and_recency(
    session: Session,
) -> None:
    group, user = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None

    for index in range(3):
        item = crud.create_homework(
            session, group, user, _parsed(description=f"n{index}"), f"n{index}"
        )
        item.created_at = datetime(2026, 1, 1, 10, 0) + timedelta(minutes=index)
    session.flush()

    recent = crud.get_recent_homework_for_subject(
        session, group.id, subject.id, days=3650, limit=2
    )

    assert [item.description for item in recent] == ["n2", "n1"]


# --- личные расписания и плавающие дедлайны (Шаг 14.2а) ---


def _group_with_two_students(session: Session) -> tuple[Group, User, User]:
    group, owner = crud.create_group(
        session, owner_telegram_user_id=42, owner_full_name="Аня"
    )
    assert crud.join_group_by_code(session, group.invite_code, 99, "Борис") is not None
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None
    return group, owner, member


def _subject_on_weekdays(
    session: Session,
    group: Group,
    name: str,
    weekdays: list[int],
    *,
    user_id: int | None = None,
    week_type: str = crud.WEEK_TYPE_EVERY,
) -> Subject:
    subject = crud.get_or_create_subject(session, group, name)
    assert subject is not None
    for weekday in weekdays:
        crud.upsert_schedule_entry(
            session,
            group.id,
            weekday,
            subject.id,
            week_type=week_type,
            user_id=user_id,
        )
    return subject


def _homework_with_schedule_deadline(
    session: Session,
    group: Group,
    user: User,
    subject: Subject,
    created_on: date,
):
    item = crud.create_homework(
        session,
        group,
        user,
        _parsed(subject=subject.name),
        "текст",
        deadline_from_schedule=True,
    )
    item.created_at = datetime(
        created_on.year, created_on.month, created_on.day, 10, 0
    )
    session.flush()
    return item


def test_schedule_slots_are_isolated_between_group_and_students(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None

    group_slot = crud.upsert_schedule_entry(session, group.id, 1, math.id)
    a_slot = crud.upsert_schedule_entry(
        session, group.id, 1, math.id, user_id=student_a.id
    )
    b_slot = crud.upsert_schedule_entry(
        session, group.id, 1, math.id, user_id=student_b.id
    )

    # Один и тот же (weekday, subject, week_type) живёт отдельно в трёх областях.
    assert len({group_slot.id, a_slot.id, b_slot.id}) == 3
    assert group_slot.user_id is None
    assert a_slot.user_id == student_a.id
    assert b_slot.user_id == student_b.id
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 3

    # Шаг 22.1: повтор больше не схлопывается — в каждой области появляется
    # ещё по слоту (идемпотентность теперь отвечает не БД, а клиент).
    extra_group = crud.add_schedule_entry(session, group.id, 1, math.id)
    extra_a = crud.add_schedule_entry(
        session, group.id, 1, math.id, user_id=student_a.id
    )
    assert extra_group.user_id is None
    assert extra_a.user_id == student_a.id
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 5

    assert crud.has_group_schedule(session, group.id) is True
    assert crud.has_personal_schedule(session, group.id, student_a.id) is True
    assert crud.has_personal_schedule(session, group.id, 123_456) is False


def test_duplicate_group_slots_are_allowed(session: Session) -> None:
    """Шаг 22.1: два одинаковых слота в общей области — не ошибка БД."""
    group, _student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None
    crud.upsert_schedule_entry(session, group.id, 1, math.id)

    # Прямая вставка в обход CRUD: раньше её ловил частичный UNIQUE-индекс,
    # теперь ограничения нет — в один день бывает две пары одного предмета.
    session.add(
        ScheduleEntry(
            group_id=group.id,
            user_id=None,
            weekday=1,
            subject_id=math.id,
            week_type=crud.WEEK_TYPE_EVERY,
        )
    )
    session.flush()

    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 2


def test_duplicate_personal_slots_are_allowed(session: Session) -> None:
    group, student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None
    crud.upsert_schedule_entry(session, group.id, 1, math.id, user_id=student_a.id)

    session.add(
        ScheduleEntry(
            group_id=group.id,
            user_id=student_a.id,
            weekday=1,
            subject_id=math.id,
            week_type=crud.WEEK_TYPE_EVERY,
        )
    )
    session.flush()

    assert (
        session.scalar(
            select(func.count())
            .select_from(ScheduleEntry)
            .where(ScheduleEntry.user_id == student_a.id)
        )
        == 2
    )


def test_list_schedule_effective_falls_back_personal_then_group_then_empty(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None

    # Ни общего, ни личного расписания.
    assert (
        crud.list_schedule(
            session, group.id, user_id=student_a.id, effective=True
        )
        == []
    )

    group_slot = crud.upsert_schedule_entry(session, group.id, 1, math.id)
    assert [
        entry.id
        for entry in crud.list_schedule(
            session, group.id, user_id=student_a.id, effective=True
        )
    ] == [group_slot.id]

    personal_slot = crud.upsert_schedule_entry(
        session, group.id, 4, math.id, user_id=student_a.id
    )
    # Личное перекрывает общее ЦЕЛИКОМ: общий слот не подмешивается.
    assert [
        entry.id
        for entry in crud.list_schedule(
            session, group.id, user_id=student_a.id, effective=True
        )
    ] == [personal_slot.id]
    # У второго студента личного нет — он по-прежнему на общем.
    assert [
        entry.id
        for entry in crud.list_schedule(
            session, group.id, user_id=student_b.id, effective=True
        )
    ] == [group_slot.id]

    # effective=False — строго своя область, без фолбэка.
    assert crud.list_schedule(session, group.id, user_id=student_b.id) == []
    assert [entry.id for entry in crud.list_schedule(session, group.id)] == [
        group_slot.id
    ]


def test_delete_schedule_entry_respects_schedule_scope(session: Session) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None
    group_slot = crud.upsert_schedule_entry(session, group.id, 1, math.id)
    a_slot = crud.upsert_schedule_entry(
        session, group.id, 4, math.id, user_id=student_a.id
    )

    # Личный запрос не удаляет общий слот, а групповой — личный.
    assert (
        crud.delete_schedule_entry(
            session, group.id, group_slot.id, user_id=student_a.id
        )
        is False
    )
    assert crud.delete_schedule_entry(session, group.id, a_slot.id) is False
    # Чужой личный слот тоже не удаляется.
    assert (
        crud.delete_schedule_entry(
            session, group.id, a_slot.id, user_id=student_b.id
        )
        is False
    )

    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 2

    assert crud.delete_schedule_entry(session, group.id, group_slot.id) is True
    assert (
        crud.delete_schedule_entry(
            session, group.id, a_slot.id, user_id=student_a.id
        )
        is True
    )
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 0


def test_copy_group_schedule_to_personal_and_clear(session: Session) -> None:
    group, student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    assert math is not None and physics is not None

    # Пустое общее расписание даёт пустое личное.
    assert crud.copy_group_schedule_to_personal(session, group.id, student_a.id) == []

    crud.upsert_schedule_entry(session, group.id, 0, math.id)
    crud.upsert_schedule_entry(
        session, group.id, 2, physics.id, week_type=crud.WEEK_TYPE_ODD
    )

    copied = crud.copy_group_schedule_to_personal(session, group.id, student_a.id)

    assert [
        (entry.weekday, entry.subject_id, entry.week_type) for entry in copied
    ] == [
        (0, math.id, crud.WEEK_TYPE_EVERY),
        (2, physics.id, crud.WEEK_TYPE_ODD),
    ]
    assert all(entry.user_id == student_a.id for entry in copied)
    # Копия, а не перенос: общее расписание на месте.
    assert len(crud.list_schedule(session, group.id)) == 2
    assert crud.has_group_schedule(session, group.id) is True

    # Повторное копирование не размножает слоты.
    assert (
        len(crud.copy_group_schedule_to_personal(session, group.id, student_a.id))
        == 2
    )
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 4

    assert crud.clear_personal_schedule(session, group.id, student_a.id) == 2
    assert crud.list_schedule(session, group.id, user_id=student_a.id) == []
    # Общее расписание сброс личного не трогает.
    assert len(crud.list_schedule(session, group.id)) == 2
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 2


def test_copy_group_schedule_to_personal_copies_lesson_details(
    session: Session,
) -> None:
    """Шаг 22.1: копия переносит номер, время, аудиторию и преподавателя."""
    group, student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None

    crud.add_schedule_entry(
        session,
        group.id,
        0,
        math.id,
        lesson_number=2,
        lesson_time="09:45–11:15",
        room="ауд. 305",
        teacher="Иванов И. И.",
    )
    # Две пары одного предмета в день копируются обе.
    crud.add_schedule_entry(
        session,
        group.id,
        0,
        math.id,
        lesson_number=3,
        lesson_time="11:30",
        room="ауд. 101",
    )

    copied = crud.copy_group_schedule_to_personal(session, group.id, student_a.id)

    assert [
        (
            entry.lesson_number,
            entry.lesson_time,
            entry.room,
            entry.teacher,
        )
        for entry in copied
    ] == [
        (2, "09:45–11:15", "ауд. 305", "Иванов И. И."),
        (3, "11:30", "ауд. 101", None),
    ]


def test_bulk_save_schedule_append_and_replace_are_scoped(session: Session) -> None:
    group, student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    assert math is not None and physics is not None

    # append (replace=False) добавляет к существующему.
    assert [
        (entry.weekday, entry.subject_id)
        for entry in crud.bulk_save_schedule(
            session, group.id, [(0, math.id, crud.WEEK_TYPE_EVERY)]
        )
    ] == [(0, math.id)]
    assert (
        len(
            crud.bulk_save_schedule(
                session, group.id, [(2, physics.id, crud.WEEK_TYPE_EVERY)]
            )
        )
        == 2
    )

    # Личный replace не стирает общее расписание.
    personal = crud.bulk_save_schedule(
        session,
        group.id,
        [
            (1, math.id, crud.WEEK_TYPE_EVERY),
            (1, physics.id, crud.WEEK_TYPE_ODD),
        ],
        user_id=student_a.id,
        replace=True,
    )
    assert len(personal) == 2
    assert all(entry.user_id == student_a.id for entry in personal)
    assert len(crud.list_schedule(session, group.id)) == 2

    # Групповой replace не стирает личное расписание.
    group_slots = crud.bulk_save_schedule(
        session, group.id, [(3, math.id, crud.WEEK_TYPE_EVERY)], replace=True
    )
    assert [
        (entry.weekday, entry.subject_id) for entry in group_slots
    ] == [(3, math.id)]
    assert len(crud.list_schedule(session, group.id, user_id=student_a.id)) == 2

    # Личный replace заменяет личное целиком.
    personal = crud.bulk_save_schedule(
        session,
        group.id,
        [(4, physics.id, crud.WEEK_TYPE_EVERY)],
        user_id=student_a.id,
        replace=True,
    )
    assert [
        (entry.weekday, entry.subject_id) for entry in personal
    ] == [(4, physics.id)]
    assert len(crud.list_schedule(session, group.id)) == 1


def test_bulk_save_schedule_keeps_duplicates_inside_one_batch(
    session: Session,
) -> None:
    """Шаг 22.1: две одинаковые пары в одной пачке — две строки.

    Распознанное расписание может содержать два раза один предмет в день;
    молча выбросить вторую пару значило бы потерять половину дня.
    """
    group, student, _other = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None

    saved = crud.bulk_save_schedule(
        session,
        group.id,
        [
            crud.ScheduleSlotInput(
                weekday=1, subject_id=math.id, lesson_number=1, lesson_time="08:00"
            ),
            crud.ScheduleSlotInput(
                weekday=1, subject_id=math.id, lesson_number=2, lesson_time="09:45"
            ),
        ],
        user_id=student.id,
        replace=True,
    )

    assert [(entry.weekday, entry.lesson_number) for entry in saved] == [
        (1, 1),
        (1, 2),
    ]
    assert (
        session.scalar(
            select(func.count())
            .select_from(ScheduleEntry)
            .where(ScheduleEntry.user_id == student.id)
        )
        == 2
    )


def test_bulk_save_schedule_keeps_lesson_details_and_legacy_tuples(
    session: Session,
) -> None:
    """Старые тройки продолжают работать, детали пары сохраняются целиком."""
    group, _student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    assert math is not None and physics is not None

    saved = crud.bulk_save_schedule(
        session,
        group.id,
        [
            (0, math.id, crud.WEEK_TYPE_EVERY),
            crud.ScheduleSlotInput(
                weekday=0,
                subject_id=physics.id,
                lesson_number=2,
                lesson_time="09:45 - 11:15",
                room="ауд. 305",
                teacher="Иванов И. И.",
            ),
        ],
        replace=True,
    )

    # Слот с номером пары идёт раньше слота без деталей (NULLS LAST).
    assert [entry.subject_id for entry in saved] == [physics.id, math.id]
    detail = saved[0]
    assert detail.lesson_number == 2
    # CRUD чистит только пробелы; нормализация тире в времени — в парсере
    # (`_normalize_lesson_time`), потому что оттуда приходит ответ модели.
    assert detail.lesson_time == "09:45 - 11:15"
    assert detail.room == "ауд. 305"
    assert detail.teacher == "Иванов И. И."
    assert saved[1].lesson_number is None
    assert saved[1].lesson_time is None


def test_bulk_save_schedule_validates_week_types_before_writing(
    session: Session,
) -> None:
    group, _student_a, _student_b = _group_with_two_students(session)
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None
    crud.upsert_schedule_entry(session, group.id, 0, math.id)

    with pytest.raises(ValueError):
        crud.bulk_save_schedule(
            session,
            group.id,
            [(1, math.id, crud.WEEK_TYPE_EVERY), (2, math.id, "sometimes")],
            replace=True,
        )

    # Ошибка в середине пачки не оставила БД в полуимпортированном виде.
    assert [
        (entry.weekday, entry.subject_id)
        for entry in crud.list_schedule(session, group.id)
    ] == [(0, math.id)]


def test_resolve_homework_deadlines_uses_each_students_own_schedule(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    # Общее расписание: математика в среду. У Бориса личное: в пятницу.
    math = _subject_on_weekdays(session, group, "Математика", [2])
    crud.upsert_schedule_entry(
        session, group.id, 4, math.id, user_id=student_b.id
    )
    item = _homework_with_schedule_deadline(
        session, group, student_a, math, MONDAY
    )

    assert crud.get_next_lesson_date(
        session, group.id, math.id, MONDAY
    ) == date(2026, 10, 14)
    assert crud.get_next_lesson_date(
        session, group.id, math.id, MONDAY, user_id=student_a.id
    ) == date(2026, 10, 14)
    assert crud.get_next_lesson_date(
        session, group.id, math.id, MONDAY, user_id=student_b.id
    ) == date(2026, 10, 16)

    assert crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=student_a.id
    ) == {item.id: date(2026, 10, 14)}
    assert crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=student_b.id
    ) == {item.id: date(2026, 10, 16)}


def test_resolve_homework_deadlines_counts_from_created_at_not_today(
    session: Session,
) -> None:
    group, student_a, _student_b = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [2])
    # Задание создано в понедельник почти месяц назад: срок уже прошёл.
    old_monday = date.today() - timedelta(days=28)
    old_monday -= timedelta(days=old_monday.weekday())
    item = _homework_with_schedule_deadline(
        session, group, student_a, math, old_monday
    )

    assert crud.resolve_homework_deadlines(session, group.id, [item]) == {
        item.id: old_monday + timedelta(days=2)
    }


def test_resolve_homework_deadlines_keeps_explicit_deadline_for_everyone(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [2])
    crud.upsert_schedule_entry(
        session, group.id, 4, math.id, user_id=student_b.id
    )

    # Явный срок (четверг) задан пользователем — расписание не участвует.
    thursday = date(2026, 10, 15)
    item = crud.create_homework(
        session, group, student_a, _parsed(deadline=thursday), "текст"
    )
    assert item.deadline_from_schedule is False

    for user_id in (None, student_a.id, student_b.id):
        assert crud.resolve_homework_deadlines(
            session, group.id, [item], user_id=user_id
        ) == {item.id: thursday}


def test_resolve_homework_deadlines_personal_schedule_without_subject_gives_none(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [2])
    # У Бориса есть личное расписание, но математики в нём нет.
    _subject_on_weekdays(session, group, "Физика", [4], user_id=student_b.id)
    item = _homework_with_schedule_deadline(
        session, group, student_a, math, MONDAY
    )

    assert crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=student_a.id
    ) == {item.id: date(2026, 10, 14)}
    # Чужой день из общего расписания не подтягивается.
    assert crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=student_b.id
    ) == {item.id: None}


def test_resolve_homework_deadlines_without_subject_is_none(session: Session) -> None:
    group, student_a, _student_b = _group_with_two_students(session)
    item = crud.create_homework(
        session,
        group,
        student_a,
        _parsed(subject=None),
        "без предмета",
        deadline_from_schedule=True,
    )

    assert crud.resolve_homework_deadlines(session, group.id, [item]) == {
        item.id: None
    }
    assert crud.resolve_homework_deadlines(session, group.id, []) == {}


def test_personal_schedule_inherits_group_week_parity(session: Session) -> None:
    group = _biweekly_group(session)
    assert crud.join_group_by_code(session, group.invite_code, 99, "Борис") is not None
    member = session.scalar(select(User).where(User.telegram_user_id == 99))
    assert member is not None
    math = crud.get_or_create_subject(session, group, "Математика")
    assert math is not None

    # У группы якорь чётности; личный слот Бориса стоит только на ЧЁТНОЙ неделе.
    crud.upsert_schedule_entry(
        session,
        group.id,
        1,
        math.id,
        week_type=crud.WEEK_TYPE_EVEN,
        user_id=member.id,
    )
    next_even_tuesday = MONDAY + timedelta(days=8)

    assert (
        crud.get_next_lesson_date(
            session, group.id, math.id, MONDAY, user_id=member.id
        )
        == next_even_tuesday
    )

    item = _homework_with_schedule_deadline(session, group, member, math, MONDAY)
    assert crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=member.id
    ) == {item.id: next_even_tuesday}


# --- Шаг 18: приоритет расписания и перепривязка старых ДЗ ---------------


def test_list_active_schedule_subject_names_uses_personal_then_group(
    session: Session,
) -> None:
    group, student_a, student_b = _group_with_two_students(session)
    # Общее расписание: математика дважды (один предмет) и физика.
    _subject_on_weekdays(session, group, "Математика", [0, 2])
    _subject_on_weekdays(session, group, "Физика", [4])
    # Личное расписание Бориса целиком перекрывает общее.
    _subject_on_weekdays(session, group, "История", [1], user_id=student_b.id)

    assert crud.list_active_schedule_subject_names(session, group.id) == [
        "Математика",
        "Физика",
    ]
    assert crud.list_active_schedule_subject_names(
        session, group.id, user_id=student_a.id
    ) == ["Математика", "Физика"]
    assert crud.list_active_schedule_subject_names(
        session, group.id, user_id=student_b.id
    ) == ["История"]

    other_group, _owner = crud.create_group(session, owner_telegram_user_id=77)
    assert crud.list_active_schedule_subject_names(session, other_group.id) == []


def test_get_rebind_candidates_uses_only_group_schedule_subjects(
    session: Session,
) -> None:
    group, owner, member = _group_with_two_students(session)
    in_schedule = _subject_on_weekdays(session, group, "Математика", [0])
    personal_only = _subject_on_weekdays(
        session, group, "История", [1], user_id=member.id
    )
    dangling = crud.get_or_create_subject(session, group, "Матан")
    assert dangling is not None

    in_schedule_item = crud.create_homework(
        session, group, owner, _parsed(subject="Математика"), "ок"
    )
    outside_item = crud.create_homework(
        session, group, owner, _parsed(subject="Матан"), "старое"
    )
    subjectless_item = crud.create_homework(
        session, group, owner, _parsed(subject=None), "без предмета"
    )

    candidates, schedule_subjects = crud.get_rebind_candidates(session, group.id)

    assert [subject.name for subject in schedule_subjects] == ["Математика"]
    assert {item.id for item in candidates} == {
        outside_item.id,
        subjectless_item.id,
    }
    assert in_schedule_item.id not in {item.id for item in candidates}
    # Личный предмет-предмет в общее расписание не попадает.
    assert personal_only.id not in {subject.id for subject in schedule_subjects}
    assert in_schedule.id in {subject.id for subject in schedule_subjects}


def test_apply_homework_subject_rebind_sets_subject_and_floating_deadline(
    session: Session,
) -> None:
    group, owner, _member = _group_with_two_students(session)
    old_subject = crud.get_or_create_subject(session, group, "Матан")
    assert old_subject is not None
    new_subject = _subject_on_weekdays(session, group, "Математический анализ", [2])
    item = _homework_with_schedule_deadline(
        session, group, owner, old_subject, MONDAY
    )
    assert item.deadline is None

    updated = crud.apply_homework_subject_rebind(
        session, group.id, {item.id: new_subject.id}
    )

    assert updated == 1
    assert item.subject_id == new_subject.id
    # Срок посчитан от даты создания (понедельник) к среде той же недели.
    assert item.deadline == date(2026, 10, 14)
    assert item.deadline_from_schedule is True
    # Осиротевший старый предмет убран, чтобы не захламлять known_subjects.
    assert crud.find_subject_by_name(session, group.id, "Матан") is None


def test_apply_homework_subject_rebind_keeps_explicit_deadline(
    session: Session,
) -> None:
    group, owner, _member = _group_with_two_students(session)
    old_subject = crud.get_or_create_subject(session, group, "Матан")
    assert old_subject is not None
    new_subject = _subject_on_weekdays(session, group, "Математический анализ", [2])
    explicit = date(2026, 10, 15)
    item = crud.create_homework(
        session,
        group,
        owner,
        _parsed(subject="Матан", deadline=explicit),
        "текст",
    )
    assert item.deadline_from_schedule is False

    crud.apply_homework_subject_rebind(session, group.id, {item.id: new_subject.id})

    assert item.subject_id == new_subject.id
    # Явную дату пользователя не трогаем, флаг не переключаем.
    assert item.deadline == explicit
    assert item.deadline_from_schedule is False


def test_apply_homework_subject_rebind_keeps_subject_used_by_personal_schedule(
    session: Session,
) -> None:
    group, owner, member = _group_with_two_students(session)
    old_subject = _subject_on_weekdays(
        session, group, "Физкультура", [4], user_id=member.id
    )
    new_subject = _subject_on_weekdays(session, group, "Математический анализ", [2])
    item = _homework_with_schedule_deadline(
        session, group, owner, old_subject, MONDAY
    )

    crud.apply_homework_subject_rebind(session, group.id, {item.id: new_subject.id})

    # На старый предмет ссылается чужое личное расписание — удалять нельзя.
    kept = crud.find_subject_by_name(session, group.id, "Физкультура")
    assert kept is not None and kept.id == old_subject.id


def test_apply_homework_subject_rebind_ignores_foreign_group(session: Session) -> None:
    group, owner, _member = _group_with_two_students(session)
    other_group, _other_owner = crud.create_group(session, owner_telegram_user_id=77)
    item = crud.create_homework(
        session, group, owner, _parsed(subject="Матан"), "текст"
    )
    foreign_subject = crud.get_or_create_subject(session, other_group, "История")
    assert foreign_subject is not None

    updated = crud.apply_homework_subject_rebind(
        session, group.id, {item.id: foreign_subject.id}
    )

    assert updated == 0
    assert item.subject_id != foreign_subject.id


def test_sync_floating_deadlines_after_slot_shift(session: Session) -> None:
    group, owner, _member = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [1])  # вторник
    item = _homework_with_schedule_deadline(session, group, owner, math, MONDAY)
    # Кэш прошлого расчёта — вторник той же недели.
    item.deadline = date(2026, 10, 13)
    explicit = crud.create_homework(
        session,
        group,
        owner,
        _parsed(subject="Математика", deadline=date(2026, 10, 20)),
        "явная дата",
    )
    session.flush()

    # Пара переехала с вторника на четверг.
    tuesday_slot = session.scalar(
        select(ScheduleEntry).where(
            ScheduleEntry.group_id == group.id,
            ScheduleEntry.weekday == 1,
        )
    )
    assert tuesday_slot is not None
    assert crud.delete_schedule_entry(session, group.id, tuesday_slot.id) is True
    crud.upsert_schedule_entry(session, group.id, 3, math.id)

    updated = crud.sync_floating_deadlines_for_group(session, group.id)

    assert updated == 1
    assert item.deadline == date(2026, 10, 15)
    # Явная дата осталась нетронутой.
    assert explicit.deadline == date(2026, 10, 20)


def test_sync_floating_deadlines_reports_zero_when_nothing_moved(
    session: Session,
) -> None:
    group, owner, _member = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [1])
    item = _homework_with_schedule_deadline(session, group, owner, math, MONDAY)
    item.deadline = date(2026, 10, 13)
    session.flush()

    assert crud.sync_floating_deadlines_for_group(session, group.id) == 0
    assert item.deadline == date(2026, 10, 13)


# --- личные задания (Шаг 23.1) ---


def test_can_view_and_edit_homework_matrix(session: Session) -> None:
    group, owner, member = _group_with_two_students(session)
    group_item = crud.create_homework(
        session, group, owner, _parsed(description="групповое"), "групповое"
    )
    personal_item = crud.create_homework(
        session,
        group,
        member,
        _parsed(description="личное"),
        "личное",
        personal_user_id=member.id,
    )

    # Групповое задание видно всем, правит — только участник с правом публикации.
    assert crud.can_view_homework(owner, group, group_item) is True
    assert crud.can_view_homework(member, group, group_item) is True
    assert crud.can_edit_homework(session, owner, group, group_item) is True
    assert crud.can_edit_homework(session, member, group, group_item) is False

    # Личное задание видит и правит ТОЛЬКО его владелец, даже без права постить.
    assert crud.can_view_homework(member, group, personal_item) is True
    assert crud.can_edit_homework(session, member, group, personal_item) is True
    assert crud.can_view_homework(owner, group, personal_item) is False
    assert crud.can_edit_homework(session, owner, group, personal_item) is False

    # Выдали право публикации — участник может править и групповое задание.
    member.can_post = True
    session.flush()
    assert crud.can_edit_homework(session, member, group, group_item) is True


def test_create_personal_homework_sets_personal_user_id(session: Session) -> None:
    group, owner, member = _group_with_two_students(session)

    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(),
        "личное",
        personal_user_id=member.id,
    )
    group_item = crud.create_homework(session, group, owner, _parsed(), "групповое")

    assert personal.personal_user_id == member.id
    assert personal.created_by == member.id
    assert group_item.personal_user_id is None


def test_list_homework_hides_foreign_personal_items_and_respects_scope(
    session: Session,
) -> None:
    group, owner, member = _group_with_two_students(session)
    crud.create_homework(session, group, owner, _parsed(description="общее"), "общее")
    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(description="личное"),
        "личное",
        personal_user_id=member.id,
    )

    owner_items = crud.list_homework(
        session, group.id, include_archived=True, user_id=owner.id
    )
    member_items = crud.list_homework(
        session, group.id, include_archived=True, user_id=member.id
    )
    assert personal.id not in {item.id for item in owner_items}
    assert personal.id in {item.id for item in member_items}

    member_personal = crud.list_homework(
        session,
        group.id,
        include_archived=True,
        user_id=member.id,
        scope="personal",
    )
    member_group = crud.list_homework(
        session,
        group.id,
        include_archived=True,
        user_id=member.id,
        scope="group",
    )
    assert [item.id for item in member_personal] == [personal.id]
    assert personal.id not in {item.id for item in member_group}

    # У владельца личных заданий нет — scope="personal" пуст.
    assert (
        crud.list_homework(
            session,
            group.id,
            include_archived=True,
            user_id=owner.id,
            scope="personal",
        )
        == []
    )


def test_search_homework_hides_foreign_personal_items(session: Session) -> None:
    group, owner, member = _group_with_two_students(session)
    crud.create_homework(
        session, group, owner, _parsed(description="общее задание"), "общее"
    )
    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(description="личное задание"),
        "личное",
        personal_user_id=member.id,
    )

    owner_found = crud.search_homework(
        session, group.id, "личное", user_id=owner.id
    )
    member_found = crud.search_homework(
        session, group.id, "личное", user_id=member.id
    )

    assert owner_found == []
    assert [item.id for item in member_found] == [personal.id]


def test_recent_homework_for_dedup_hides_foreign_personal_items(
    session: Session,
) -> None:
    group, owner, member = _group_with_two_students(session)
    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(subject="Математика"),
        "личное",
        personal_user_id=member.id,
    )

    assert crud.get_recent_homework_for_subject(
        session, group.id, personal.subject_id, user_id=owner.id
    ) == []
    assert [
        item.id
        for item in crud.get_recent_homework_for_subject(
            session, group.id, personal.subject_id, user_id=member.id
        )
    ] == [personal.id]


def test_update_homework_deadline_branches(session: Session) -> None:
    group, owner, _member = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [2])
    item = crud.create_homework(
        session, group, owner, _parsed(deadline=date(2026, 10, 1)), "x"
    )

    # Явная дата — сохраняется, плавающий режим выключается.
    crud.update_homework(
        session, group, item, deadline_provided=True, deadline=date(2026, 10, 15)
    )
    assert item.deadline == date(2026, 10, 15)
    assert item.deadline_from_schedule is False

    # Явный null — снимает срок.
    crud.update_homework(session, group, item, deadline_provided=True, deadline=None)
    assert item.deadline is None
    assert item.deadline_from_schedule is False

    # deadline_from_schedule=True — срок по расписанию актуального предмета.
    expected = crud.get_next_lesson_date(session, group.id, math.id, user_id=None)
    crud.update_homework(
        session,
        group,
        item,
        deadline_from_schedule_provided=True,
        deadline_from_schedule=True,
    )
    assert item.deadline == expected
    assert item.deadline_from_schedule is True


def test_update_homework_subject_change_recalculates_floating_deadline(
    session: Session,
) -> None:
    group, owner, _member = _group_with_two_students(session)
    physics = _subject_on_weekdays(session, group, "Физика", [4])  # пятница
    dangling = crud.get_or_create_subject(session, group, "Матан")
    assert dangling is not None
    item = crud.create_homework(
        session,
        group,
        owner,
        _parsed(subject="Матан"),
        "x",
        deadline_from_schedule=True,
    )
    # Понедельник: ближайшая пятница — конец той же недели.
    item.created_at = datetime(2026, 10, 12, 10, 0)
    session.flush()

    crud.update_homework(
        session, group, item, subject_provided=True, subject_name="Физика"
    )

    assert item.subject_id == physics.id
    assert item.deadline == date(2026, 10, 16)
    assert item.deadline_from_schedule is True
    # Осиротевший предмет убран, чтобы не захламлять known_subjects.
    assert crud.find_subject_by_name(session, group.id, "Матан") is None

    # Снятие предмета у плавающего задания — срока тоже нет.
    crud.update_homework(
        session, group, item, subject_provided=True, subject_name=None
    )
    assert item.subject_id is None
    assert item.deadline is None


def test_update_homework_keeps_explicit_deadline_when_subject_changes(
    session: Session,
) -> None:
    group, owner, _member = _group_with_two_students(session)
    _subject_on_weekdays(session, group, "Физика", [4])
    explicit = date(2026, 10, 20)
    item = crud.create_homework(
        session,
        group,
        owner,
        _parsed(subject="Математика", deadline=explicit),
        "x",
    )

    crud.update_homework(
        session, group, item, subject_provided=True, subject_name="Физика"
    )

    assert item.subject is not None and item.subject.name == "Физика"
    assert item.deadline == explicit
    assert item.deadline_from_schedule is False


def test_update_homework_description_and_personal_schedule_owner(
    session: Session,
) -> None:
    group, _owner, member = _group_with_two_students(session)
    physics = _subject_on_weekdays(
        session, group, "Физика", [4], user_id=member.id
    )
    item = crud.create_homework(
        session,
        group,
        member,
        _parsed(subject="Физика"),
        "x",
        personal_user_id=member.id,
    )

    expected = crud.get_next_lesson_date(
        session, group.id, physics.id, user_id=member.id
    )
    crud.update_homework(
        session,
        group,
        item,
        description_provided=True,
        description="Новое описание",
        deadline_from_schedule_provided=True,
        deadline_from_schedule=True,
    )

    assert item.description == "Новое описание"
    # Личное задание считает срок по ЛИЧНОМУ расписанию владельца.
    assert item.deadline == expected


def test_get_rebind_candidates_ignores_personal_homework(session: Session) -> None:
    group, owner, member = _group_with_two_students(session)
    _subject_on_weekdays(session, group, "Математика", [0])
    dangling = crud.get_or_create_subject(session, group, "Матан")
    assert dangling is not None

    group_item = crud.create_homework(
        session, group, owner, _parsed(subject="Матан"), "групповое"
    )
    crud.create_homework(
        session,
        group,
        member,
        _parsed(subject="Матан"),
        "личное",
        personal_user_id=member.id,
    )

    candidates, _subjects = crud.get_rebind_candidates(session, group.id)

    assert {item.id for item in candidates} == {group_item.id}


def test_sync_floating_deadlines_ignores_personal_homework(session: Session) -> None:
    group, _owner, member = _group_with_two_students(session)
    math = _subject_on_weekdays(session, group, "Математика", [1])
    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(),
        "личное",
        deadline_from_schedule=True,
        personal_user_id=member.id,
    )
    personal.deadline = date(2026, 10, 13)
    session.flush()

    # Пара переехала с вторника на четверг — личное задание это не трогает.
    crud.upsert_schedule_entry(session, group.id, 3, math.id)

    assert crud.sync_floating_deadlines_for_group(session, group.id) == 0
    assert personal.deadline == date(2026, 10, 13)


def test_delete_homework_cascades_and_returns_storage_paths(session: Session) -> None:
    group, owner, member = _group_with_two_students(session)
    item = crud.create_homework(
        session,
        group,
        owner,
        _parsed(),
        "x",
        attachments=[
            {
                "telegram_file_id": "file-id",
                "file_type": "photo",
                "storage_path": "1/file.png",
            }
        ],
    )
    crud.toggle_completion(session, item.id, member.id)
    session.flush()

    paths = crud.delete_homework(session, group, item)

    assert paths == ["1/file.png"]
    assert session.get(HomeworkItem, item.id) is None
    assert session.scalar(select(func.count()).select_from(Attachment)) == 0
    assert session.scalar(select(func.count()).select_from(Completion)) == 0


def test_delete_homework_cleans_orphan_subject(session: Session) -> None:
    group, owner, _member = _group_with_two_students(session)
    dangling = crud.get_or_create_subject(session, group, "Матан")
    assert dangling is not None
    item = crud.create_homework(
        session, group, owner, _parsed(subject="Матан"), "x"
    )

    crud.delete_homework(session, group, item)

    assert crud.find_subject_by_name(session, group.id, "Матан") is None


def test_leave_group_deletes_personal_homework_and_keeps_group_homework(
    session: Session,
) -> None:
    group, _owner, member = _group_with_two_students(session)
    group_item = crud.create_homework(
        session, group, member, _parsed(description="групповое"), "групповое"
    )
    personal = crud.create_homework(
        session,
        group,
        member,
        _parsed(description="личное"),
        "личное",
        personal_user_id=member.id,
    )
    crud.toggle_completion(session, personal.id, member.id)
    session.flush()

    assert crud.leave_group(session, member.telegram_user_id) is True

    assert session.get(HomeworkItem, personal.id) is None
    # Групповое задание, созданное участником, остаётся в группе.
    assert session.get(HomeworkItem, group_item.id) is not None
    assert session.scalar(select(func.count()).select_from(Completion)) == 0
