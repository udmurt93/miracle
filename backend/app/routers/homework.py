from __future__ import annotations

import base64
import binascii
import logging
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud, storage
from backend.app.auth import BearerUserId, resolve_telegram_user_id
from backend.app.config import get_settings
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
    MAX_ATTACHMENTS_PER_HOMEWORK,
    AttachmentAddRequest,
    AttachmentCreate,
    AttachmentOut,
    HomeworkConfirmRequest,
    HomeworkDraftOut,
    HomeworkDraftRequest,
    HomeworkOut,
)

logger = logging.getLogger("miracle.api.homework")

router = APIRouter(prefix="/homework", tags=["homework"])


def _attachments_dir() -> Path:
    """Каталог вложений из настроек — читается на каждый вызов.

    Не константа модуля: тесты подменяют ATTACHMENTS_DIR и сбрасывают кэш
    настроек, а настройки можно поменять без перезапуска процесса.
    """
    return Path(get_settings().attachments_dir)


def _attachment_download_url(attachment: Attachment) -> str | None:
    """Ссылка на скачивание: есть только если файл сохранён на сервере."""
    if attachment.storage_path is None:
        return None
    return f"/attachments/{attachment.id}"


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
            mime_type=attachment.mime_type,
            file_size=attachment.file_size,
            download_url=_attachment_download_url(attachment),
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
        logger.error(
            "LLM unavailable on %s: %s",
            getattr(func, "__name__", func),
            exc.reason,
        )
        raise HTTPException(
            status_code=503, detail="LLM service is temporarily unavailable"
        ) from exc
    except LLMParsingError as exc:
        logger.error(
            "LLM response is not parsable on %s: %s | response=%r",
            getattr(func, "__name__", func),
            exc.reason,
            (exc.raw_response or "")[:300],
        )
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


def _decode_attachment_base64(raw: str) -> bytes:
    """Декодировать base64 вложения; битая строка — 400, а не 500."""
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail="Attachment file_base64 is not valid base64"
        ) from exc


def _build_attachment_record(
    attachment: AttachmentCreate, group_id: int
) -> dict:
    """Схема вложения → словарь для модели, с сохранением файла на диск.

    Байты пишутся ДО записи в БД: это позволяет роутеру почистить только что
    созданные файлы при откате транзакции. Ошибки формата/размера — это
    ответы пользователю (400/413), а не внутренние сбои.
    """
    storage_path: str | None = None
    mime_type: str | None = attachment.mime_type
    file_size: int | None = None

    if attachment.file_base64 is not None:
        data = _decode_attachment_base64(attachment.file_base64)
        try:
            storage_path, mime_type, file_size = storage.save_attachment_bytes(
                _attachments_dir(),
                group_id,
                data,
                filename=attachment.filename,
                mime_type=attachment.mime_type,
                max_bytes=get_settings().max_attachment_bytes,
            )
        except storage.FileTooLargeError as exc:
            raise HTTPException(
                status_code=413, detail="Attachment is too large"
            ) from exc
        except storage.UnsupportedFileTypeError as exc:
            raise HTTPException(
                status_code=400, detail=str(exc)
            ) from exc

    file_type = attachment.file_type
    if file_type is None:
        # Тип выводим из нормализованного mime; если файла нет, это вложение
        # из Telegram — документ безопаснее как значение по умолчанию.
        file_type = (
            "photo"
            if (mime_type or "").startswith("image/")
            else "document"
        )

    return {
        "telegram_file_id": attachment.telegram_file_id,
        "file_type": file_type,
        "storage_path": storage_path,
        "mime_type": mime_type,
        "file_size": file_size,
    }


def _delete_stored_files(records: list[dict]) -> None:
    """Убрать с диска файлы, записанные до отката транзакции."""
    for record in records:
        storage.delete_attachment_file(_attachments_dir(), record.get("storage_path"))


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

    # Предметы активного расписания участника (Шаг 18) — приоритетный список
    # для парсера: «матан» должно вернуться как «Математический анализ», иначе
    # задание не привяжется к паре и автодедлайн не посчитать. Остальные
    # предметы группы остаются подсказкой про написание.
    schedule_subjects = crud.list_active_schedule_subject_names(
        session, group.id, user_id=user.id
    )
    schedule_keys = {name.strip().casefold() for name in schedule_subjects}
    known_subjects = [
        name
        for name in _known_subjects(session, group.id)
        if name.strip().casefold() not in schedule_keys
    ]

    parsed = _call_llm(
        parse_homework_text,
        payload.raw_text,
        known_subjects=known_subjects,
        today=date.today(),
        clarifications=payload.clarifications,
        schedule_subjects=schedule_subjects,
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

    # Файлы пишем на диск ДО транзакции: при любом сбое ниже их нужно убрать,
    # иначе в хранилище остаются осиротевшие файлы без строки в БД.
    records: list[dict] = []
    try:
        for attachment in payload.attachments:
            records.append(_build_attachment_record(attachment, group.id))
        item = crud.create_homework(
            session,
            group,
            user,
            parsed,
            payload.raw_text,
            records,
            deadline_from_schedule=is_floating,
        )
        session.commit()
    except Exception:
        session.rollback()
        _delete_stored_files(records)
        raise
    session.refresh(item)
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=user.id
    )
    return _to_homework_out(item, parsed, deadlines=deadlines)


@router.get("", response_model=list[HomeworkOut])
def list_homework_endpoint(
    telegram_user_id: int | None = None,
    include_archived: bool = False,
    sort_by: Literal["subject", "deadline"] = "subject",
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> list[HomeworkOut]:
    """Список заданий группы. По умолчанию без архива (просрочка > 7 дней).

    `sort_by=deadline` — порядок по срочности (Шаг 18): ближайший срок сверху,
    задания без срока в конце. Дефолт "subject" сохраняет прежний порядок.
    Срок везде ДЕЙСТВУЮЩИЙ для запрашивающего (личное → общее расписание).
    """
    telegram_user_id = resolve_telegram_user_id(telegram_user_id, bearer_id)
    user, group = _resolve_group_for_user(session, telegram_user_id)
    items = crud.list_homework(
        session,
        group.id,
        include_archived=include_archived,
        user_id=user.id,
        sort_by=sort_by,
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


@router.post("/{homework_id}/attachments", response_model=AttachmentOut)
def add_attachment_endpoint(
    homework_id: int,
    payload: AttachmentAddRequest,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> AttachmentOut:
    """Добавить вложение к уже сохранённому заданию своей группы.

    Права те же, что у публикации ДЗ: добавлять файл может тот, кто имеет
    право публиковать. Задание ищется по группе запрашивающего, поэтому
    чужое неотличимо от несуществующего (404). Лимит
    `MAX_ATTACHMENTS_PER_HOMEWORK` проверяется до сохранения файла.
    """
    telegram_user_id = resolve_telegram_user_id(payload.telegram_user_id, bearer_id)
    user, group = _resolve_posting_user(session, telegram_user_id)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")

    if len(item.attachments) >= MAX_ATTACHMENTS_PER_HOMEWORK:
        raise HTTPException(
            status_code=400,
            detail=(
                "A homework item cannot have more than "
                f"{MAX_ATTACHMENTS_PER_HOMEWORK} attachments"
            ),
        )

    record = _build_attachment_record(payload, group.id)
    try:
        stored = crud.add_attachment(session, item.id, record)
        session.commit()
    except Exception:
        session.rollback()
        _delete_stored_files([record])
        raise
    session.refresh(stored)
    return _to_attachment_out([stored])[0]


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
