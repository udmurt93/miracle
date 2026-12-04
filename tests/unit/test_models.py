from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import configure_mappers

from backend.app.models import (
    Attachment,
    Base,
    Completion,
    Group,
    HomeworkItem,
    ScheduleEntry,
    Subject,
    User,
)


def test_metadata_has_all_tables() -> None:
    assert set(Base.metadata.tables) == {
        "groups",
        "users",
        "subjects",
        "homework_items",
        "attachments",
        "completions",
        "schedule_entries",
        "notification_settings",
    }


def _unique_column_sets(table_name: str) -> set[frozenset[str]]:
    table = Base.metadata.tables[table_name]
    return {
        frozenset(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }


def test_unique_constraints() -> None:
    assert frozenset({"invite_code"}) in _unique_column_sets("groups")
    assert frozenset({"telegram_user_id"}) in _unique_column_sets("users")
    assert frozenset({"group_id", "name"}) in _unique_column_sets("subjects")
    # У schedule_entries уникальности нет вовсе: в один день может стоять
    # несколько пар одного предмета (Шаг 22.1).
    assert _unique_column_sets("schedule_entries") == set()
    assert frozenset({"homework_item_id", "user_id"}) in _unique_column_sets(
        "completions"
    )


def test_schedule_entry_has_no_unique_slot_indexes() -> None:
    """Шаг 22.1: уникальности по слоту больше нет — в день бывает 2 пары.

    Два частичных UNIQUE-индекса (общая и личная область) запрещали второй
    слот того же предмета в тот же день. В вузе это нормальное расписание,
    поэтому ограничение снято совсем, а не «ослаблено».
    """
    table = Base.metadata.tables["schedule_entries"]

    assert table.indexes == set()
    assert _unique_column_sets("schedule_entries") == set()


def test_schedule_entry_lesson_details_columns() -> None:
    """Шаг 22.1: номер пары, время, аудитория и преподаватель — nullable."""
    schedule_entries = Base.metadata.tables["schedule_entries"]

    assert schedule_entries.c.lesson_number.nullable is True
    assert schedule_entries.c.lesson_number.type.python_type is int
    assert schedule_entries.c.lesson_time.nullable is True
    assert schedule_entries.c.lesson_time.type.length == 50
    assert schedule_entries.c.room.nullable is True
    assert schedule_entries.c.room.type.length == 100
    assert schedule_entries.c.teacher.nullable is True
    assert schedule_entries.c.teacher.type.length == 150


def test_schedule_entry_user_id_and_homework_deadline_flag() -> None:
    schedule_entries = Base.metadata.tables["schedule_entries"]
    homework_items = Base.metadata.tables["homework_items"]

    # NULL — общее расписание группы, значение — личное расписание участника.
    assert schedule_entries.c.user_id.nullable is True

    # Флаг «срок считается по расписанию», а не явная дата.
    assert homework_items.c.deadline_from_schedule.nullable is False
    assert homework_items.c.deadline_from_schedule.default.arg is False
    assert str(homework_items.c.deadline_from_schedule.server_default.arg) == "false"


def test_schedule_mode_and_week_type_defaults() -> None:
    groups = Base.metadata.tables["groups"]
    schedule_entries = Base.metadata.tables["schedule_entries"]

    # Новые группы остаются еженедельными, старые слоты — «каждую неделю»:
    # на этом держится совместимость с уже существующими данными.
    assert groups.c.schedule_mode.nullable is False
    assert str(groups.c.schedule_mode.default.arg) == "weekly"
    assert str(groups.c.schedule_mode.server_default.arg) == "weekly"
    assert groups.c.schedule_mode.type.length == 20

    # Якоря чётности у новой группы нет: он появляется только с biweekly.
    assert groups.c.parity_anchor.nullable is True

    assert schedule_entries.c.week_type.nullable is False
    assert str(schedule_entries.c.week_type.default.arg) == "every"
    assert str(schedule_entries.c.week_type.server_default.arg) == "every"
    assert schedule_entries.c.week_type.type.length == 10


def test_foreign_keys() -> None:
    def fk_targets(table_name: str) -> dict[str, str]:
        table = Base.metadata.tables[table_name]
        return {fk.parent.name: fk.target_fullname for fk in table.foreign_keys}

    assert fk_targets("users") == {"group_id": "groups.id"}
    assert fk_targets("groups") == {"owner_user_id": "users.id"}
    assert fk_targets("subjects") == {"group_id": "groups.id"}
    assert fk_targets("schedule_entries") == {
        "group_id": "groups.id",
        "subject_id": "subjects.id",
        "user_id": "users.id",
    }
    assert fk_targets("homework_items") == {
        "group_id": "groups.id",
        "subject_id": "subjects.id",
        "created_by": "users.id",
        "personal_user_id": "users.id",
    }
    assert fk_targets("attachments") == {"homework_item_id": "homework_items.id"}
    assert fk_targets("completions") == {
        "homework_item_id": "homework_items.id",
        "user_id": "users.id",
    }


def test_nullability_rules() -> None:
    homework_items = Base.metadata.tables["homework_items"]
    assert homework_items.c.raw_text.nullable is False
    assert homework_items.c.subject_id.nullable is True
    assert homework_items.c.deadline.nullable is True
    assert Base.metadata.tables["users"].c.group_id.nullable is True
    assert Base.metadata.tables["groups"].c.invite_code.nullable is False
    assert Base.metadata.tables["groups"].c.owner_user_id.nullable is False
    assert Base.metadata.tables["schedule_entries"].c.week_type.nullable is False


def test_relationships_are_configured() -> None:
    configure_mappers()

    assert Group.users.property.mapper.class_ is User
    assert Group.owner.property.mapper.class_ is User
    assert Group.subjects.property.mapper.class_ is Subject
    assert Group.homework_items.property.mapper.class_ is HomeworkItem
    assert Group.schedule_entries.property.mapper.class_ is ScheduleEntry
    assert HomeworkItem.attachments.property.mapper.class_ is Attachment
    assert HomeworkItem.completions.property.mapper.class_ is Completion
    assert User.group.property.mapper.class_ is Group
    assert User.owned_groups.property.mapper.class_ is Group
    assert ScheduleEntry.group.property.mapper.class_ is Group
    assert ScheduleEntry.subject.property.mapper.class_ is Subject
    assert Completion.user.property.mapper.class_ is User
