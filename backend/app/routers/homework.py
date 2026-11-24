from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.auth import BearerUserId, resolve_telegram_user_id
from backend.app.db import get_db
from backend.app.llm.parser import (
    LLMParsingError,
    LLMUnavailableError,
    check_duplicate,
    parse_homework_text,
)
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import Attachment, Group, HomeworkItem, Subject, User
from backend.app.schemas import (
    AttachmentOut,
    HomeworkConfirmRequest,
    HomeworkDraftOut,
    HomeworkDraftRequest,
    HomeworkOut,
)

router = APIRouter(prefix="/homework", tags=["homework"])


def _to_attachment_out(attachments: list[Attachment]) -> list[AttachmentOut]:
    """Вложения задания в порядке id.

    Порядок задаётся здесь, а не в запросе: `order_by()` у `selectinload`,
    которым грузятся коллекции, в текущей версии SQLAlchemy отсутствует.
    Сортировка нужна, чтобы бот (12.2) показывал файлы в стабильном порядке,
    а не в том, какой случайно вернула СУБД.
    """
    return [
        AttachmentOut(
            id=attachment.id,
            telegram_file_id=attachment.telegram_file_id,
            file_type=attachment.file_type,
        )
        for attachment in sorted(attachments, key=lambda attachment: attachment.id)
    ]


def _to_homework_out(
    item: HomeworkItem,
    parsed: ParsedHomework | None = None,
    is_duplicate: bool = False,
    deadlines: dict[int, date | None] | None = None,
) -> HomeworkOut:
    """Собрать ответ API из модели.

    needs_clarification/clarification_question не хранятся в БД, поэтому
    заполняем их из результата парсинга на POST и значениями по умолчанию на GET.

    `deadlines` — карта сроков «глазами запрашивающего» (см.
    `crud.resolve_homework_deadlines`). Для задания со сроком по расписанию в
    колонке `deadline` лежит NULL, и без карты участник видел бы «срока нет».
    Если карта не передана (например, в ответе на подтверждение дубликата без
    расписания), отдаём срок как он сохранён.
    """
    deadline = item.deadline
    if deadlines is not None:
        deadline = deadlines.get(item.id, item.deadline)

    return HomeworkOut(
        id=item.id,
        subject=item.subject.name if item.subject is not None else None,
        description=item.description,
        deadline=deadline,
        # Флаг имеет смысл только когда срок реально посчитан: у задания,
        # которое считается по расписанию, но предмета в нём нет, дата None,
        # и клиенту нечего объяснять пользователю.
        deadline_from_schedule=bool(
            item.deadline_from_schedule and deadline is not None
        ),
        needs_clarification=parsed.needs_clarification if parsed is not None else False,
        clarification_question=(
            parsed.clarification_question if parsed is not None else None
        ),
        created_at=item.created_at,
        completed_by=[c.user.telegram_user_id for c in item.completions],
        is_duplicate=is_duplicate,
        attachments=_to_attachment_out(item.attachments),
    )


def _call_llm(func, *args, **kwargs):
    """Вызвать LLM-функцию и перевести её ошибки в HTTP-коды.

    503 — модель недоступна (503/429 после ретраев или сетевой обрыв); это
    временно, клиент может повторить. 502 — модель ответила, но ответ не
    разобрался: это ошибка шлюза, а не пользователя. Раньше такие ошибки
    уходили наружу необработанным 500 (техдолг 13.2).
    """
    try:
        return func(*args, **kwargs)
    except LLMUnavailableError as exc:
        raise HTTPException(
            status_code=503, detail="LLM service is temporarily unavailable"
        ) from exc
    except LLMParsingError as exc:
        raise HTTPException(
            status_code=502, detail="Failed to parse LLM response"
        ) from exc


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


def _resolve_posting_user(session: Session, telegram_user_id: int) -> tuple[User, Group]:
    """Пользователь, его группа и право публикации: 404 / 400 / 403."""
    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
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
    return user, group


def _known_subjects(session: Session, group_id: int) -> list[str]:
    return list(
        session.scalars(select(Subject.name).where(Subject.group_id == group_id))
    )


@router.post("/draft", response_model=HomeworkDraftOut)
def draft_homework_endpoint(
    payload: HomeworkDraftRequest,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> HomeworkDraftOut:
    """Разобрать сообщение и вернуть черновик. В БД НИЧЕГО не записывается.

    Ни `commit`, ни `flush`, ни `get_or_create_subject`: предмет только ищется
    среди существующих. Запись появляется лишь после подтверждения
    (POST /homework), поэтому мусор вроде «машина» в списке не оседает.
    """
    telegram_user_id = resolve_telegram_user_id(payload.telegram_user_id, bearer_id)
    user, group = _resolve_posting_user(session, telegram_user_id)

    parsed = _call_llm(
        parse_homework_text,
        payload.raw_text,
        _known_subjects(session, group.id),
        date.today(),
        payload.clarifications,
    )

    subject = crud.find_subject_by_name(session, group.id, parsed.subject)

    # Срок без явного указания пользователя подставляем по его активному
    # расписанию (личное перекрывает общее). Это чистое вычисление в памяти:
    # черновик остаётся read-only.
    deadline = parsed.deadline
    deadline_from_schedule = False
    if deadline is None and subject is not None:
        scheduled_deadline = crud.get_next_lesson_date(
            session, group.id, subject.id, user_id=user.id
        )
        if scheduled_deadline is not None:
            deadline = scheduled_deadline
            deadline_from_schedule = True

    candidates_items = crud.get_recent_homework_for_subject(
        session,
        group.id,
        subject.id if subject is not None else None,
    )

    is_duplicate = False
    duplicate_of_id = None
    duplicate_description = None
    if candidates_items:
        candidates = [
            {
                "id": candidate.id,
                "raw_text": candidate.raw_text,
                "description": candidate.description or "",
            }
            for candidate in candidates_items
        ]
        found_id = _call_llm(check_duplicate, payload.raw_text, candidates)
        existing = next(
            (item for item in candidates_items if item.id == found_id), None
        )
        if existing is not None:
            is_duplicate = True
            # id отдаём боту: он вернёт его в confirm, и подтверждение дубликата
            # вернёт существующую запись вместо создания второй.
            duplicate_of_id = existing.id
            duplicate_description = existing.description

    return HomeworkDraftOut(
        subject=parsed.subject,
        description=parsed.description,
        deadline=deadline,
        needs_clarification=parsed.needs_clarification,
        clarification_question=parsed.clarification_question,
        is_duplicate=is_duplicate,
        duplicate_of_id=duplicate_of_id,
        duplicate_description=duplicate_description,
        deadline_from_schedule=deadline_from_schedule,
    )


@router.post("", response_model=HomeworkOut)
def confirm_homework_endpoint(
    payload: HomeworkConfirmRequest,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> HomeworkOut:
    """Сохранить подтверждённый черновик. LLM здесь не вызывается вообще."""
    telegram_user_id = resolve_telegram_user_id(payload.telegram_user_id, bearer_id)
    user, group = _resolve_posting_user(session, telegram_user_id)

    if payload.duplicate_of_id is not None:
        existing = session.get(HomeworkItem, payload.duplicate_of_id)
        if existing is not None and existing.group_id == group.id:
            # Дубликат не перезаписывается: возвращаем существующее задание
            # с его собственными вложениями и ничего не дописываем.
            deadlines = crud.resolve_homework_deadlines(
                session, group.id, [existing], user_id=user.id
            )
            return _to_homework_out(
                existing, is_duplicate=True, deadlines=deadlines
            )

    parsed = ParsedHomework(
        subject=payload.subject,
        # description в ParsedHomework обязателен, а в БД колонка nullable —
        # поэтому пустое описание подтверждённого задания пишем как "".
        description=payload.description or "",
        deadline=payload.deadline,
        # Подтверждённое задание уточнений не требует по определению.
        needs_clarification=False,
        clarification_question=None,
    )
    # Флаг «срок плавающий»: либо он посчитан по расписанию в черновике, либо
    # явной даты вообще нет. Второе — важный случай: задание без даты при
    # пустом общем расписании не должно замирать на None у всех. Оно ложится
    # в личное расписание тех студентов, у кого предмет есть, а остальным
    # отдаётся None (см. resolve_homework_deadlines).
    is_floating = payload.deadline_from_schedule or payload.deadline is None
    item = crud.create_homework(
        session,
        group,
        user,
        parsed,
        payload.raw_text,
        [attachment.model_dump() for attachment in payload.attachments],
        deadline_from_schedule=is_floating,
    )
    session.commit()
    session.refresh(item)
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=user.id
    )
    return _to_homework_out(item, parsed, deadlines=deadlines)


@router.get("", response_model=list[HomeworkOut])
def list_homework_endpoint(
    telegram_user_id: int | None = None,
    include_archived: bool = False,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> list[HomeworkOut]:
    """Список заданий группы. По умолчанию без архива (просрочка > 7 дней)."""
    telegram_user_id = resolve_telegram_user_id(telegram_user_id, bearer_id)
    user, group = _resolve_group_for_user(session, telegram_user_id)
    items = crud.list_homework(
        session,
        group.id,
        include_archived=include_archived,
        user_id=user.id,
    )
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, items, user_id=user.id
    )
    return [_to_homework_out(item, deadlines=deadlines) for item in items]


# Статический путь `/search` объявлен ПЕРЕД динамическим `/{homework_id}`:
# иначе `GET /homework/search` попал бы в динамический роут и вернул бы 422
# «search не является int». Порядок «от частного к общему» важен, поэтому
# новые статические пути тоже должны объявляться выше.
@router.get("/search", response_model=list[HomeworkOut])
def search_homework_endpoint(
    telegram_user_id: int | None = None,
    q: str = "",
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> list[HomeworkOut]:
    """Поиск по предмету и описанию всех заданий группы, включая архивные."""
    if not q.strip():
        raise HTTPException(status_code=400, detail="Search query is empty")

    telegram_user_id = resolve_telegram_user_id(telegram_user_id, bearer_id)
    user, group = _resolve_group_for_user(session, telegram_user_id)
    items = crud.search_homework(session, group.id, q)
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, items, user_id=user.id
    )
    return [_to_homework_out(item, deadlines=deadlines) for item in items]


@router.get("/{homework_id}", response_model=HomeworkOut)
def get_homework_endpoint(
    homework_id: int,
    telegram_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> HomeworkOut:
    """Одно задание своей группы вместе с вложениями (для отправки файлов в боте).

    Задание чужой группы неотличимо от несуществующего: 404 в обоих случаях.
    """
    telegram_user_id = resolve_telegram_user_id(telegram_user_id, bearer_id)
    user, group = _resolve_group_for_user(session, telegram_user_id)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=user.id
    )
    return _to_homework_out(item, deadlines=deadlines)


@router.post("/{homework_id}/toggle-completion")
def toggle_completion_endpoint(
    homework_id: int,
    telegram_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> dict[str, bool]:
    """Переключить отметку выполнения своей группы.

    Задание ищется вместе с группой пользователя: чужое задание неотличимо от
    несуществующего (404). Без этой проверки любой зарегистрированный
    пользователь мог бы отмечать/снимать чужие задания, зная id.
    """
    telegram_user_id = resolve_telegram_user_id(telegram_user_id, bearer_id)
    user, group = _resolve_group_for_user(session, telegram_user_id)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")

    completed = crud.toggle_completion(session, item.id, user.id)
    session.commit()
    return {"completed": completed}
