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
    assert frozenset(
        {"group_id", "weekday", "subject_id", "week_type"}
    ) in _unique_column_sets("schedule_entries")
    assert frozenset({"homework_item_id", "user_id"}) in _unique_column_sets(
        "completions"
    )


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
    }
    assert fk_targets("homework_items") == {
        "group_id": "groups.id",
        "subject_id": "subjects.id",
        "created_by": "users.id",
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
