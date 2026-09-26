from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Completion, Group, HomeworkItem, Subject, User


def get_or_create_group(session: Session, telegram_chat_id: int) -> Group:
    """Вернуть группу по chat_id, создав её при первом обращении."""
    group = session.scalar(
        select(Group).where(Group.telegram_chat_id == telegram_chat_id)
    )
    if group is None:
        group = Group(telegram_chat_id=telegram_chat_id)
        session.add(group)
        session.flush()
    return group


def get_or_create_user(
    session: Session,
    group: Group,
    telegram_user_id: int,
    full_name: str | None = None,
) -> User:
    """Вернуть пользователя по telegram_user_id, создав его при необходимости.

    Имя и группу существующего пользователя обновляем, если пришло новое.
    """
    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
    )
    if user is None:
        user = User(
            telegram_user_id=telegram_user_id,
            full_name=full_name,
            group_id=group.id,
        )
        session.add(user)
        session.flush()
        return user

    if full_name is not None and user.full_name != full_name:
        user.full_name = full_name
    if user.group_id != group.id:
        user.group_id = group.id
    return user


def get_or_create_subject(
    session: Session, group: Group, name: str | None
) -> Subject | None:
    """Вернуть предмет группы по имени. None на входе → None на выходе."""
    if name is None:
        return None

    subject = session.scalar(
        select(Subject).where(Subject.group_id == group.id, Subject.name == name)
    )
    if subject is None:
        subject = Subject(group_id=group.id, name=name)
        session.add(subject)
        session.flush()
    return subject


def create_homework(
    session: Session,
    group: Group,
    user: User,
    parsed: ParsedHomework,
    raw_text: str,
) -> HomeworkItem:
    """Сохранить HomeworkItem из результата парсинга."""
    subject = get_or_create_subject(session, group, parsed.subject)
    item = HomeworkItem(
        group_id=group.id,
        subject_id=subject.id if subject is not None else None,
        raw_text=raw_text,
        description=parsed.description,
        deadline=parsed.deadline,
        created_by=user.id,
    )
    session.add(item)
    session.flush()
    return item


def list_homework(session: Session, group_id: int) -> list[HomeworkItem]:
    """Задания группы: по имени предмета, затем по дедлайну (NULLS LAST), затем по created_at."""
    stmt = (
        select(HomeworkItem)
        .outerjoin(Subject, HomeworkItem.subject_id == Subject.id)
        .where(HomeworkItem.group_id == group_id)
        .order_by(
            Subject.name.asc().nulls_last(),
            HomeworkItem.deadline.asc().nulls_last(),
            HomeworkItem.created_at.asc(),
        )
    )
    return list(session.scalars(stmt).all())


def get_recent_homework_for_subject(
    session: Session,
    group_id: int,
    subject_id: int | None,
    days: int = 14,
    limit: int = 10,
) -> list[HomeworkItem]:
    """Недавние задания по предмету для проверки дубликатов.

    subject_id=None → пустой список: дедуп применяем только к заданиям
    с определённым предметом.
    """
    if subject_id is None:
        return []

    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = (
        select(HomeworkItem)
        .where(
            HomeworkItem.group_id == group_id,
            HomeworkItem.subject_id == subject_id,
            HomeworkItem.created_at >= since,
        )
        .order_by(HomeworkItem.created_at.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def toggle_completion(session: Session, homework_item_id: int, user_id: int) -> bool:
    """Переключить отметку выполнения.

    Возвращает True, если задание теперь отмечено выполненным, и False, если
    отметку сняли.
    """
    completion = session.scalar(
        select(Completion).where(
            Completion.homework_item_id == homework_item_id,
            Completion.user_id == user_id,
        )
    )
    if completion is None:
        session.add(
            Completion(homework_item_id=homework_item_id, user_id=user_id)
        )
        session.flush()
        return True

    session.delete(completion)
    session.flush()
    return False
