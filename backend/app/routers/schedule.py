from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.db import get_db
from backend.app.models import Group, ScheduleEntry, User
from backend.app.schemas import (
    ScheduleEntryCreateRequest,
    ScheduleEntryDeleteRequest,
    ScheduleEntryOut,
    ScheduleModeOut,
    ScheduleModeUpdateRequest,
)

router = APIRouter(prefix="/schedule", tags=["schedule"])


def _resolve_member(session: Session, telegram_user_id: int) -> tuple[User, Group]:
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


def _require_owner(user: User, group: Group) -> None:
    """403, если пользователь не владелец своей группы."""
    if group.owner_user_id != user.id:
        raise HTTPException(
            status_code=403, detail="Only the group owner can change the schedule"
        )


def _current_week_parity(group: Group) -> str | None:
    """Чётность идущей недели: "odd"/"even" для biweekly с якорем, иначе None.

    Считается на бэкенде по той же причине, что и в статусе группы: правило
    "parity_anchor — понедельник нечётной недели" не должно дублироваться
    у клиентов.
    """
    if (
        group.schedule_mode != crud.SCHEDULE_MODE_BIWEEKLY
        or group.parity_anchor is None
    ):
        return None
    return crud.get_week_parity(date.today(), group.parity_anchor)


def _to_schedule_mode_out(group: Group) -> ScheduleModeOut:
    return ScheduleModeOut(
        schedule_mode=group.schedule_mode,
        current_week_parity=_current_week_parity(group),
    )


def _to_schedule_out(entry: ScheduleEntry) -> ScheduleEntryOut:
    return ScheduleEntryOut(
        id=entry.id,
        weekday=entry.weekday,
        subject=entry.subject.name,
        week_type=entry.week_type,
    )


@router.get("", response_model=list[ScheduleEntryOut])
def list_schedule_endpoint(
    telegram_user_id: int,
    session: Session = Depends(get_db),
) -> list[ScheduleEntryOut]:
    """Расписание группы: доступно любому её участнику (не только владельцу)."""
    _user, group = _resolve_member(session, telegram_user_id)
    return [
        _to_schedule_out(entry)
        for entry in crud.list_schedule(session, group.id)
    ]


@router.post("", response_model=ScheduleEntryOut)
def add_schedule_entry_endpoint(
    payload: ScheduleEntryCreateRequest,
    session: Session = Depends(get_db),
) -> ScheduleEntryOut:
    """Добавить предмет в расписание дня. Только владелец группы.

    Повтор того же (weekday, subject, week_type) идемпотентен:
    `upsert_schedule_entry` вернёт существующий слот, дубль не создаётся.
    Предмет ищется/создаётся регистронезависимо (`get_or_create_subject`),
    поэтому «  математика  » попадает в уже существующую «Математика».

    Слоты "odd"/"even" допустимы только в режиме "biweekly": в "weekly" они
    не участвуют в расчёте дедлайна, и молча проигнорированный слот выглядел
    бы как поломка автодедлайна.
    """
    user, group = _resolve_member(session, payload.telegram_user_id)
    _require_owner(user, group)

    if (
        group.schedule_mode != crud.SCHEDULE_MODE_BIWEEKLY
        and payload.week_type != crud.WEEK_TYPE_EVERY
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "Week type other than 'every' requires the biweekly schedule; "
                "switch the group to biweekly first"
            ),
        )

    subject = crud.get_or_create_subject(session, group, payload.subject)
    if subject is None:
        # Имя из одних пробелов предметом не считается.
        raise HTTPException(status_code=400, detail="Subject name must not be empty")

    entry = crud.upsert_schedule_entry(
        session, group.id, payload.weekday, subject.id, payload.week_type
    )
    session.commit()
    session.refresh(entry)
    return _to_schedule_out(entry)


@router.post("/delete")
def delete_schedule_entry_endpoint(
    payload: ScheduleEntryDeleteRequest,
    session: Session = Depends(get_db),
) -> dict[str, bool]:
    """Удалить слот расписания. Только владелец группы.

    POST, а не DELETE — по образцу `POST /groups/leave`: в клиенте бота
    используется один простой метод вместо набора HTTP-глаголов.
    """
    user, group = _resolve_member(session, payload.telegram_user_id)
    _require_owner(user, group)

    deleted = crud.delete_schedule_entry(session, group.id, payload.entry_id)
    if not deleted:
        # Нет слота или он из чужой группы — для запросившего это одно и то же.
        raise HTTPException(status_code=404, detail="Schedule entry not found")

    session.commit()
    return {"deleted": True}


@router.post("/mode", response_model=ScheduleModeOut)
def update_schedule_mode_endpoint(
    payload: ScheduleModeUpdateRequest,
    session: Session = Depends(get_db),
) -> ScheduleModeOut:
    """Переключить режим расписания группы ("weekly" / "biweekly").

    Только владелец. Включение biweekly требует чётности: либо она уже
    сохранена в группе (parity_anchor), либо приходит в current_week_parity.
    Эту проверку делает CRUD (`ValueError`) — здесь она превращается в 400.

    Переход на "weekly" не удаляет ни слоты, ни якорь: возврат в biweekly не
    должен требовать повторного ввода чётности (см. 13.1).
    """
    user, group = _resolve_member(session, payload.telegram_user_id)
    _require_owner(user, group)

    try:
        crud.set_group_schedule_mode(
            session,
            group,
            payload.schedule_mode,
            current_week_parity=payload.current_week_parity,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session.commit()
    return _to_schedule_mode_out(group)
