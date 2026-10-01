from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.db import get_db
from backend.app.llm.parser import check_duplicate, parse_homework_text
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Group, HomeworkItem, Subject, User
from backend.app.schemas import HomeworkCreate, HomeworkOut

router = APIRouter(prefix="/homework", tags=["homework"])


def _to_homework_out(
    item: HomeworkItem,
    parsed: ParsedHomework | None = None,
    is_duplicate: bool = False,
) -> HomeworkOut:
    """Собрать ответ API из модели.

    needs_clarification/clarification_question не хранятся в БД, поэтому
    заполняем их из результата парсинга на POST и значениями по умолчанию на GET.
    """
    return HomeworkOut(
        id=item.id,
        subject=item.subject.name if item.subject is not None else None,
        description=item.description,
        deadline=item.deadline,
        needs_clarification=parsed.needs_clarification if parsed is not None else False,
        clarification_question=(
            parsed.clarification_question if parsed is not None else None
        ),
        created_at=item.created_at,
        completed_by=[c.user.telegram_user_id for c in item.completions],
        is_duplicate=is_duplicate,
    )


def _resolve_group_for_user(session: Session, telegram_user_id: int) -> tuple[User, Group]:
    """Найти пользователя и его группу.

    404, если пользователя нет; 404, если он ещё не вступил ни в одну группу.
    """
    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
    )
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")
    return user, group


@router.post("", response_model=HomeworkOut)
def create_homework_endpoint(
    payload: HomeworkCreate,
    session: Session = Depends(get_db),
) -> HomeworkOut:
    user = session.scalar(
        select(User).where(User.telegram_user_id == payload.telegram_user_id)
    )
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.group_id is None:
        raise HTTPException(status_code=400, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=400, detail="User is not in a group")

    if not crud.user_can_post(session, user):
        raise HTTPException(
            status_code=403,
            detail="Only members allowed to post can submit homework",
        )

    known_subjects = list(
        session.scalars(select(Subject.name).where(Subject.group_id == group.id))
    )
    parsed = parse_homework_text(payload.raw_text, known_subjects, date.today())

    subject = crud.get_or_create_subject(session, group, parsed.subject)
    candidates_items = crud.get_recent_homework_for_subject(
        session,
        group.id,
        subject.id if subject is not None else None,
    )
    if candidates_items:
        candidates = [
            {
                "id": candidate.id,
                "raw_text": candidate.raw_text,
                "description": candidate.description or "",
            }
            for candidate in candidates_items
        ]
        duplicate_of_id = check_duplicate(payload.raw_text, candidates)
        if duplicate_of_id is not None:
            existing = session.get(HomeworkItem, duplicate_of_id)
            if existing is not None:
                session.commit()
                session.refresh(existing)
                return _to_homework_out(existing, is_duplicate=True)

    item = crud.create_homework(session, group, user, parsed, payload.raw_text)
    session.commit()
    session.refresh(item)
    return _to_homework_out(item, parsed)


@router.get("", response_model=list[HomeworkOut])
def list_homework_endpoint(
    telegram_user_id: int,
    session: Session = Depends(get_db),
) -> list[HomeworkOut]:
    _user, group = _resolve_group_for_user(session, telegram_user_id)
    return [_to_homework_out(item) for item in crud.list_homework(session, group.id)]


@router.post("/{homework_id}/toggle-completion")
def toggle_completion_endpoint(
    homework_id: int,
    telegram_user_id: int,
    session: Session = Depends(get_db),
) -> dict[str, bool]:
    item = session.get(HomeworkItem, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")

    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
    )
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    completed = crud.toggle_completion(session, item.id, user.id)
    session.commit()
    return {"completed": completed}
