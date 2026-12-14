from __future__ import annotations

import base64
import binascii
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud, storage
from backend.app.auth import (
    BearerIdentity,
    UserIdentity,
    resolve_user_identity,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.llm.parser import (
    LLMParsingError,
    LLMUnavailableError,
    check_duplicate,
    parse_homework_edit,
    parse_homework_text,
    rerank_homework_search,
)
from backend.app.llm.schemas import HomeworkEditPatch, ParsedHomework
from backend.app.models import Attachment, Group, HomeworkItem, Subject, User
from backend.app.schemas import (
    MAX_ATTACHMENTS_PER_HOMEWORK,
    AttachmentAddRequest,
    AttachmentCreate,
    AttachmentOut,
    HomeworkConfirmRequest,
    HomeworkDraftOut,
    HomeworkDraftRequest,
    HomeworkEditDraftOut,
    HomeworkEditDraftRequest,
    HomeworkEditFieldOut,
    HomeworkOut,
    HomeworkUpdateRequest,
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
    can_edit: bool = False,
    requester_id: int | None = None,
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
        # completed_by исторически содержит Telegram id. У VK-пользователя
        # его нет — не подставляем None в list[int].
        completed_by=[
            c.user.telegram_user_id
            for c in item.completions
            if c.user.telegram_user_id is not None
        ],
        is_duplicate=is_duplicate,
        is_personal=item.personal_user_id is not None,
        can_edit=can_edit,
        completed=bool(
            requester_id is not None
            and any(c.user_id == requester_id for c in item.completions)
        ),
        is_archived=bool(
            deadline is not None
            and deadline
            < date.today() - timedelta(days=crud.ARCHIVED_GRACE_DAYS)
        ),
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


def _resolve_group_for_user(
    session: Session, identity: UserIdentity
) -> tuple[User, Group]:
    """Найти пользователя и его группу.

    404, если пользователя нет; 404, если он ещё не вступил ни в одну группу.
    Пользователь ищется по платформенному id (Telegram или VK).
    """
    user = crud.find_user_by_identity(session, identity)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")
    return user, group


def _resolve_homework_author(
    session: Session, identity: UserIdentity, scope: str
) -> tuple[User, Group]:
    """Пользователь и группа для создания/черновика задания.

    Коды прежние: 404 — нет пользователя, 400 — он не в группе. Право
    публикации требуется ТОЛЬКО для scope="group"; личное задание может
    создать любой участник (это его собственный список).
    """
    user = crud.find_user_by_identity(session, identity)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.group_id is None:
        raise HTTPException(status_code=400, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=400, detail="User is not in a group")

    if scope == "group" and not crud.user_can_post(session, user):
        raise HTTPException(
            status_code=403,
            detail="Only members allowed to post can submit homework",
        )
    return user, group


def _get_homework_for_view(
    session: Session, user: User, group: Group, homework_id: int
) -> HomeworkItem:
    """Задание, ВИДИМОЕ запрашивающему: чужое личное — тот же 404, что и нет."""
    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None or not crud.can_view_homework(user, group, item):
        raise HTTPException(status_code=404, detail="Homework item not found")
    return item


def _require_homework_edit(
    session: Session, user: User, group: Group, item: HomeworkItem
) -> None:
    """Проверить право правки/удаления задания и его вложений.

    Чужое личное задание (включая владельца группы) — 404: о его существовании
    нельзя даже узнать. Групповое без права публикации — 403: существование
    задания не секрет, но менять его нельзя.
    """
    if item.group_id != group.id:
        raise HTTPException(status_code=404, detail="Homework item not found")
    if item.personal_user_id is not None:
        if item.personal_user_id != user.id:
            raise HTTPException(status_code=404, detail="Homework item not found")
        return
    if not crud.user_can_post(session, user):
        raise HTTPException(
            status_code=403,
            detail="Only members allowed to post can modify homework",
        )


def _can_edit_item(
    session: Session, user: User, group: Group, item: HomeworkItem
) -> bool:
    """Флаг `can_edit` для ответа: та же матрица, но без исключений."""
    return crud.can_edit_homework(session, user, group, item)


def _known_subjects(session: Session, group_id: int) -> list[str]:
    return list(
        session.scalars(select(Subject.name).where(Subject.group_id == group_id))
    )


def _build_edit_fields(
    item: HomeworkItem, patch: HomeworkEditPatch
) -> list[HomeworkEditFieldOut]:
    """Сравнить patch с текущим заданием и оставить только изменения.

    Неизменённые поля отбрасываются, даже если модель вернула их вместе с
    правкой. Пустые subject/description — не правка: описание нельзя сделать
    пустым, предмет меняется только на непустой. Срок «по расписанию» не
    подменяется выдуманной датой: у deadline тогда None, а признак едет
    отдельным полем deadline_from_schedule.

    `deadline=None` в ответе модели снимает срок, но только когда поле реально
    было в ответе (`model_fields_set`): «не трогали» и «снять» различаются
    именно этим, как в PATCH-схеме.
    """
    fields: list[HomeworkEditFieldOut] = []

    current_subject = item.subject.name if item.subject is not None else None
    new_subject = patch.subject.strip() if patch.subject is not None else None
    if new_subject and new_subject != current_subject:
        fields.append(
            HomeworkEditFieldOut(
                field="subject", before=current_subject, after=new_subject
            )
        )

    new_description = (
        patch.description.strip() if patch.description is not None else None
    )
    if new_description and new_description != item.description:
        fields.append(
            HomeworkEditFieldOut(
                field="description", before=item.description, after=new_description
            )
        )

    current_from_schedule = bool(item.deadline_from_schedule)
    # В режиме «по расписанию» в колонке deadline лежит кэш, а не срок: в
    # preview он не показывается, иначе бот выдал бы дату, которой нет.
    current_deadline = None if current_from_schedule else item.deadline

    deadline_explicit = (
        "deadline" in patch.model_fields_set
        and patch.deadline_from_schedule is not True
    )

    if patch.deadline_from_schedule is True:
        new_from_schedule = True
    elif patch.deadline_from_schedule is False:
        new_from_schedule = False
    elif deadline_explicit:
        # Явная дата или null выключает плавающий срок — как в PATCH.
        new_from_schedule = False
    else:
        new_from_schedule = current_from_schedule

    if new_from_schedule:
        new_deadline = None
    elif deadline_explicit:
        new_deadline = patch.deadline
    elif patch.deadline_from_schedule is False:
        # Автопересчёт выключили, дату не называли — остаётся сохранённая.
        new_deadline = item.deadline
    else:
        new_deadline = current_deadline

    if new_deadline != current_deadline:
        fields.append(
            HomeworkEditFieldOut(
                field="deadline",
                before=current_deadline.isoformat() if current_deadline else None,
                after=new_deadline.isoformat() if new_deadline else None,
            )
        )

    if new_from_schedule != current_from_schedule:
        fields.append(
            HomeworkEditFieldOut(
                field="deadline_from_schedule",
                before=current_from_schedule,
                after=new_from_schedule,
            )
        )

    return fields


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
        except storage.InvalidFileContentError as exc:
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
    bearer: BearerIdentity = None,
) -> HomeworkDraftOut:
    """Разобрать сообщение и вернуть черновик. В БД НИЧЕГО не записывается.

    Ни `commit`, ни `flush`, ни `get_or_create_subject`: предмет только ищется
    среди существующих. Запись появляется лишь после подтверждения
    (POST /homework), поэтому мусор вроде «машина» в списке не оседает.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_homework_author(session, identity, payload.scope)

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
        # Чужие личные задания не должны становиться «дубликатом»: иначе
        # бот раскрыл бы само их существование.
        user_id=user.id,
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
    bearer: BearerIdentity = None,
) -> HomeworkOut:
    """Сохранить подтверждённый черновик. LLM здесь не вызывается вообще."""
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_homework_author(session, identity, payload.scope)

    if payload.duplicate_of_id is not None:
        existing = session.get(HomeworkItem, payload.duplicate_of_id)
        if (
            existing is not None
            and existing.group_id == group.id
            # Чужое личное задание не может быть «дубликатом»: для клиента его
            # как будто нет, иначе через duplicate_of_id утекло бы его id.
            and crud.can_view_homework(user, group, existing)
        ):
            # Дубликат не перезаписывается: возвращаем существующее задание
            # с его собственными вложениями и ничего не дописываем.
            deadlines = crud.resolve_homework_deadlines(
                session, group.id, [existing], user_id=user.id
            )
            return _to_homework_out(
                existing,
                is_duplicate=True,
                deadlines=deadlines,
                can_edit=crud.can_edit_homework(session, user, group, existing),
                requester_id=user.id,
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
            personal_user_id=user.id if payload.scope == "personal" else None,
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
    return _to_homework_out(
        item, parsed, deadlines=deadlines, can_edit=True, requester_id=user.id
    )


@router.get("", response_model=list[HomeworkOut])
def list_homework_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    include_archived: bool = False,
    sort_by: Literal["subject", "deadline"] = "subject",
    scope: Literal["all", "group", "personal"] = "all",
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[HomeworkOut]:
    """Список заданий группы. По умолчанию без архива (просрочка > 7 дней).

    `sort_by=deadline` — порядок по срочности (Шаг 18): ближайший срок сверху,
    задания без срока в конце. Дефолт "subject" сохраняет прежний порядок.
    Срок везде ДЕЙСТВУЮЩИЙ для запрашивающего (личное → общее расписание).

    `scope` (Шаг 23.1): "all" — групповые + СВОИ личные (чужие личные не
    видны никогда), "group" — только групповые, "personal" — только свои.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)
    items = crud.list_homework(
        session,
        group.id,
        include_archived=include_archived,
        user_id=user.id,
        sort_by=sort_by,
        scope=scope,
    )
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, items, user_id=user.id
    )
    return [
        _to_homework_out(
            item,
            deadlines=deadlines,
            can_edit=_can_edit_item(session, user, group, item),
            requester_id=user.id,
        )
        for item in items
    ]


def _rerank_search_items(
    items: list[HomeworkItem], query: str
) -> list[HomeworkItem]:
    """Переранжировать keyword-кандидатов поиска по смыслу (Шаг 29.7).

    Кандидаты уже отфильтрованы SQL по группе и видимости (групповые + свои
    личные), поэтому чужие личные задания не уходят в промпт. Модель только
    переставляет и отбрасывает кандидатов; она не может добавить задание.
    Любой сбой LLM — не ошибка поиска: возвращаем исходный keyword-порядок.
    """
    candidates = [
        {
            "id": item.id,
            "subject": item.subject.name if item.subject is not None else None,
            "description": item.description or "",
        }
        for item in items
    ]
    try:
        ordered_ids = rerank_homework_search(query, candidates)
    except LLMUnavailableError as exc:
        logger.warning(
            "Search rerank fallback: LLM unavailable; query=%r candidates=%d "
            "reason=%s",
            query,
            len(candidates),
            exc.reason,
        )
        return items
    except LLMParsingError as exc:
        logger.warning(
            "Search rerank fallback: unparsable LLM response; query=%r "
            "candidates=%d reason=%s",
            query,
            len(candidates),
            exc.reason,
        )
        return items
    except Exception as exc:  # LLM-сбой не должен ронять поиск в 5xx
        logger.warning(
            "Search rerank fallback: LLM error; query=%r candidates=%d reason=%s",
            query,
            len(candidates),
            f"{type(exc).__name__}: {exc}",
        )
        return items

    by_id = {item.id: item for item in items}
    reranked: list[HomeworkItem] = []
    seen: set[int] = set()
    for homework_id in ordered_ids:
        if homework_id in seen:
            continue
        seen.add(homework_id)
        item = by_id.get(homework_id)
        if item is not None:
            reranked.append(item)

    # Пустой ordered_ids — законный ответ «ничего не подходит по смыслу». Если
    # же модель вернула id, но ни один не относится к кандидатам, это мусор:
    # показываем keyword-результаты вместо пустого экрана.
    if not reranked and ordered_ids:
        logger.warning(
            "Search rerank fallback: no valid ids from LLM; query=%r candidates=%d",
            query,
            len(candidates),
        )
        return items
    return reranked


# Статический путь `/search` объявлен ПЕРЕД динамическим `/{homework_id}`:
# иначе `GET /homework/search` попал бы в динамический роут и вернул бы 422
# «search не является int». Порядок «от частного к общему» важен, поэтому
# новые статические пути тоже должны объявляться выше.
@router.get("/search", response_model=list[HomeworkOut])
def search_homework_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    q: str = Query(default="", max_length=200),
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[HomeworkOut]:
    """Поиск по предмету и описанию всех заданий группы, включая архивные.

    Keyword/fuzzy отбирает кандидатов с запасом, LLM переранжирует их по
    смыслу (Шаг 29.7). Пустой запрос и отсутствие кандидатов — без LLM.
    """
    if not q.strip():
        raise HTTPException(status_code=400, detail="Search query is empty")

    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)
    candidates = crud.search_homework(
        session,
        group.id,
        q,
        limit=crud.SEARCH_CANDIDATE_LIMIT,
        user_id=user.id,
    )
    items = _rerank_search_items(candidates, q) if candidates else []
    items = items[: crud.SEARCH_LIMIT]
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, items, user_id=user.id
    )
    return [
        _to_homework_out(
            item,
            deadlines=deadlines,
            can_edit=_can_edit_item(session, user, group, item),
            requester_id=user.id,
        )
        for item in items
    ]


@router.post("/{homework_id}/attachments", response_model=AttachmentOut)
def add_attachment_endpoint(
    homework_id: int,
    payload: AttachmentAddRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> AttachmentOut:
    """Добавить вложение к уже сохранённому заданию своей группы.

    Права — те же, что у правки задания (Шаг 23.1): групповое задание
    меняет только участник с правом публикации, ЛИЧНОЕ — только его
    владелец (даже без права публикации). Задание ищется по группе
    запрашивающего, поэтому чужое неотличимо от несуществующего (404).
    Лимит `MAX_ATTACHMENTS_PER_HOMEWORK` проверяется до сохранения файла.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    # scope="personal" здесь значит «без проверки права публикации»: оно нужно
    # только для групповых заданий и проверяется ниже в _require_homework_edit.
    user, group = _resolve_homework_author(session, identity, "personal")

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")
    _require_homework_edit(session, user, group, item)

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
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> HomeworkOut:
    """Одно задание своей группы вместе с вложениями (для отправки файлов в боте).

    Задание чужой группы неотличимо от несуществующего: 404 в обоих случаях.
    Чужое ЛИЧНОЕ задание — тоже 404 (Шаг 23.1).
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)

    item = _get_homework_for_view(session, user, group, homework_id)
    deadlines = crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=user.id
    )
    return _to_homework_out(
        item,
        deadlines=deadlines,
        can_edit=_can_edit_item(session, user, group, item),
        requester_id=user.id,
    )


@router.post("/{homework_id}/toggle-completion")
def toggle_completion_endpoint(
    homework_id: int,
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    """Переключить отметку выполнения своей группы.

    Задание ищется вместе с группой пользователя: чужое задание неотличимо от
    несуществующего (404). Без этой проверки любой зарегистрированный
    пользователь мог бы отмечать/снимать чужие задания, зная id.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)

    item = _get_homework_for_view(session, user, group, homework_id)

    completed = crud.toggle_completion(session, item.id, user.id)
    session.commit()
    return {"completed": completed}


@router.post("/{homework_id}/edit-draft", response_model=HomeworkEditDraftOut)
def edit_draft_homework_endpoint(
    homework_id: int,
    payload: HomeworkEditDraftRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> HomeworkEditDraftOut:
    """Разобрать свободный текст правки в patch. В БД НИЧЕГО не пишется.

    LLM возвращает только изменяемые поля; роутер отбрасывает совпавшие с
    текущими и отдаёт preview «было → станет». Применение — отдельным
    PATCH /homework/{id} после подтверждения, поэтому здесь нет ни commit,
    ни flush, ни create subject.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_group_for_user(session, identity)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")
    # Чужое личное задание — 404, групповое без права публикации — 403.
    _require_homework_edit(session, user, group, item)

    raw_text = payload.raw_text.strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="raw_text must not be blank")

    current = {
        "subject": item.subject.name if item.subject is not None else None,
        "description": item.description,
        # Срок по расписанию в промпт уходит словами: дата в колонке — кэш.
        "deadline": None if item.deadline_from_schedule else item.deadline,
        "deadline_from_schedule": bool(item.deadline_from_schedule),
    }
    # Предметы расписания первыми: модель должна вернуть каноническое название,
    # иначе задание отвяжется от пары. Остальные предметы — для написания.
    schedule_subjects = crud.list_active_schedule_subject_names(
        session, group.id, user_id=user.id
    )
    known_subjects = list(
        dict.fromkeys([*schedule_subjects, *_known_subjects(session, group.id)])
    )

    patch = _call_llm(
        parse_homework_edit,
        raw_text,
        current,
        clarifications=payload.clarifications,
        today=date.today(),
        known_subjects=known_subjects,
    )

    if patch.needs_clarification:
        # Неоднозначная просьба не применяется частично: только вопрос.
        return HomeworkEditDraftOut(
            homework_id=item.id,
            fields=[],
            has_changes=False,
            needs_clarification=True,
            clarification_question=patch.clarification_question,
        )

    fields = _build_edit_fields(item, patch)
    return HomeworkEditDraftOut(
        homework_id=item.id,
        fields=fields,
        has_changes=bool(fields),
        needs_clarification=False,
        clarification_question=None,
    )


@router.patch("/{homework_id}", response_model=HomeworkOut)
def update_homework_endpoint(
    homework_id: int,
    payload: HomeworkUpdateRequest,
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> HomeworkOut:
    """Частично обновить задание (Шаг 23.1).

    Права — `can_edit_homework`: групповое задание меняет участник с правом
    публикации (403 иначе), личное — только его владелец (404 для всех
    остальных, включая владельца группы).

    Срок пересчитывается в CRUD: `deadline_from_schedule=true` важнее явной
    даты, явная дата выключает плавающий режим, `deadline=null` снимает срок,
    а смена предмета у плавающего задания пересчитывает его автоматически.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")
    _require_homework_edit(session, user, group, item)

    fields = payload.model_fields_set
    crud.update_homework(
        session,
        group,
        item,
        subject_provided="subject" in fields,
        subject_name=payload.subject,
        description_provided="description" in fields,
        description=payload.description,
        deadline_provided="deadline" in fields,
        deadline=payload.deadline,
        deadline_from_schedule_provided="deadline_from_schedule" in fields,
        deadline_from_schedule=payload.deadline_from_schedule,
    )
    session.commit()
    session.refresh(item)

    deadlines = crud.resolve_homework_deadlines(
        session, group.id, [item], user_id=user.id
    )
    return _to_homework_out(
        item, deadlines=deadlines, can_edit=True, requester_id=user.id
    )


@router.delete("/{homework_id}", status_code=204)
def delete_homework_endpoint(
    homework_id: int,
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> Response:
    """Удалить задание вместе с вложениями и отметками выполнения (Шаг 23.1).

    Сначала удаляется запись и commit(), только затем физические файлы: если
    транзакция откатится, строки в БД останутся рабочими. Отсутствие файла
    на диске не ломает ответ (`delete_attachment_file` молча пропускает).
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_group_for_user(session, identity)

    item = crud.get_homework_by_id(session, group.id, homework_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Homework item not found")
    _require_homework_edit(session, user, group, item)

    storage_paths = crud.delete_homework(session, group, item)
    session.commit()

    attachments_dir = _attachments_dir()
    for storage_path in storage_paths:
        storage.delete_attachment_file(attachments_dir, storage_path)
    return Response(status_code=204)
