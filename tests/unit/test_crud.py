from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Completion, Group, Subject, User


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


def test_get_or_create_group_is_idempotent(session: Session) -> None:
    first = crud.get_or_create_group(session, telegram_chat_id=100)
    second = crud.get_or_create_group(session, telegram_chat_id=100)

    assert first.id == second.id
    assert session.scalar(select(func.count()).select_from(Group)) == 1


def test_get_or_create_user_is_idempotent_and_updates_name(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)

    first = crud.get_or_create_user(session, group, 42, "Иван")
    second = crud.get_or_create_user(session, group, 42, "Иван Петров")

    assert first.id == second.id
    assert second.full_name == "Иван Петров"
    assert session.scalar(select(func.count()).select_from(User)) == 1


def test_get_or_create_subject_handles_none_and_is_idempotent(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)

    assert crud.get_or_create_subject(session, group, None) is None

    first = crud.get_or_create_subject(session, group, "Математика")
    second = crud.get_or_create_subject(session, group, "Математика")

    assert first is not None and second is not None
    assert first.id == second.id
    assert session.scalar(select(func.count()).select_from(Subject)) == 1


def test_same_subject_name_allowed_in_different_groups(session: Session) -> None:
    group_a = crud.get_or_create_group(session, telegram_chat_id=1)
    group_b = crud.get_or_create_group(session, telegram_chat_id=2)

    subject_a = crud.get_or_create_subject(session, group_a, "Математика")
    subject_b = crud.get_or_create_subject(session, group_b, "Математика")

    assert subject_a is not None and subject_b is not None
    assert subject_a.id != subject_b.id


def test_create_homework_links_subject_and_author(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")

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
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")

    item = crud.create_homework(session, group, user, _parsed(subject=None), "текст")

    assert item.subject_id is None
    assert item.subject is None


def test_list_homework_orders_by_subject_deadline_and_created_at(
    session: Session,
) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")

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

    items = crud.list_homework(session, group.id)

    # SQLite сортирует кириллицу по байтам UTF-8: «Математика» < «Рисование».
    assert [item.description for item in items] == [
        "math-early",
        "math-late",
        "math-null",
        "art",
        "no-subject",
    ]


def test_list_homework_uses_created_at_as_tiebreaker(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")

    second = crud.create_homework(session, group, user, _parsed(description="b"), "b")
    second.created_at = datetime(2026, 1, 2, 10, 0)
    first = crud.create_homework(session, group, user, _parsed(description="a"), "a")
    first.created_at = datetime(2026, 1, 1, 10, 0)
    session.flush()

    items = crud.list_homework(session, group.id)

    assert [item.description for item in items] == ["a", "b"]


def test_list_homework_is_scoped_to_group(session: Session) -> None:
    group_a = crud.get_or_create_group(session, telegram_chat_id=1)
    group_b = crud.get_or_create_group(session, telegram_chat_id=2)
    user_a = crud.get_or_create_user(session, group_a, 42, "Иван")
    user_b = crud.get_or_create_user(session, group_b, 43, "Пётр")

    crud.create_homework(session, group_a, user_a, _parsed(description="a"), "a")
    crud.create_homework(session, group_b, user_b, _parsed(description="b"), "b")
    session.flush()

    items = crud.list_homework(session, group_a.id)

    assert [item.description for item in items] == ["a"]


def test_toggle_completion_toggles_back_and_forth(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")
    item = crud.create_homework(session, group, user, _parsed(), "текст")

    assert crud.toggle_completion(session, item.id, user.id) is True
    assert session.scalar(select(func.count()).select_from(Completion)) == 1

    assert crud.toggle_completion(session, item.id, user.id) is False
    assert session.scalar(select(func.count()).select_from(Completion)) == 0

    assert crud.toggle_completion(session, item.id, user.id) is True
    assert session.scalar(select(func.count()).select_from(Completion)) == 1


def test_get_recent_homework_for_subject_returns_empty_for_none(session: Session) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")
    crud.create_homework(session, group, user, _parsed(subject=None), "без предмета")
    session.flush()

    assert crud.get_recent_homework_for_subject(session, group.id, None) == []


def test_get_recent_homework_for_subject_filters_by_subject_and_group(
    session: Session,
) -> None:
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    other_group = crud.get_or_create_group(session, telegram_chat_id=200)
    user = crud.get_or_create_user(session, group, 42, "Иван")
    other_user = crud.get_or_create_user(session, other_group, 43, "Пётр")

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
    group = crud.get_or_create_group(session, telegram_chat_id=100)
    user = crud.get_or_create_user(session, group, 42, "Иван")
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
