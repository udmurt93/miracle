from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Attachment, Completion, Group, ScheduleEntry, Subject, User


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


def test_leave_group_owner_keeps_group_intact(session: Session) -> None:
    """Выход владельца не удаляет группу и не сбрасывает owner_user_id."""
    group, owner = crud.create_group(session, owner_telegram_user_id=42)
    group_id, owner_user_id = group.id, group.owner_user_id

    assert crud.leave_group(session, 42) is True

    assert owner.group_id is None
    assert owner.can_post is False

    surviving = session.get(Group, group_id)
    assert surviving is not None
    assert surviving.owner_user_id == owner_user_id
    assert surviving.invite_code == group.invite_code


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


def test_upsert_schedule_entry_is_idempotent(session: Session) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    subject = crud.get_or_create_subject(session, group, "Математика")
    assert subject is not None

    first = crud.upsert_schedule_entry(session, group.id, weekday=0, subject_id=subject.id)
    second = crud.upsert_schedule_entry(session, group.id, weekday=0, subject_id=subject.id)

    assert first.id == second.id
    assert session.scalar(select(func.count()).select_from(ScheduleEntry)) == 1


def test_list_schedule_orders_by_weekday_then_id_and_exposes_subject_name(
    session: Session,
) -> None:
    group, _owner = crud.create_group(session, owner_telegram_user_id=42)
    math = crud.get_or_create_subject(session, group, "Математика")
    physics = crud.get_or_create_subject(session, group, "Физика")
    assert math is not None and physics is not None

    # Внутри одного дня порядок — по id слота: «Физика» добавлена раньше
    # «Математики», хотя её id предмета больше.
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
