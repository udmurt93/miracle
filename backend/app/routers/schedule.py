from __future__ import annotations

import base64
import binascii
import io
import logging
from dataclasses import dataclass, field
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.auth import (
    BearerIdentity,
    UserIdentity,
    resolve_user_identity,
)
from backend.app.db import get_db
from backend.app.llm.parser import (
    SUPPORTED_IMAGE_MIME_TYPES,
    SUPPORTED_TABLE_EXTENSIONS,
    LLMParsingError,
    LLMUnavailableError,
    _prepare_image_for_llm,
    extract_text_from_table,
    match_homework_subjects,
    parse_schedule_sources,
)
from backend.app.models import Group, ScheduleEntry, Subject, User
from backend.app.schemas import (
    MAX_SCHEDULE_DRAFT_FILES,
    PersonalScheduleRequest,
    ScheduleBulkSaveRequest,
    ScheduleDraftFile,
    ScheduleDraftOut,
    ScheduleDraftRequest,
    ScheduleDraftSlotOut,
    ScheduleEditScope,
    ScheduleEntryCreateRequest,
    ScheduleEntryDeleteRequest,
    ScheduleEntryOut,
    ScheduleModeOut,
    ScheduleModeUpdateRequest,
    ScheduleScope,
)

router = APIRouter(prefix="/schedule", tags=["schedule"])

logger = logging.getLogger("miracle.schedule")

# Файл расписания (CSV/XLSX/фото) целиком едет в JSON как base64: 10 МБ —
# разумный потолок для фото доски и таблицы, а не для произвольного архива.
MAX_SCHEDULE_FILE_BYTES = 10 * 1024 * 1024

# Расширение → mime для фотографий: бот может прислать файл без mime_type.
IMAGE_EXTENSION_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

# Telegram присылает CSV с разными mime: text/csv, text/comma-separated-values,
# application/vnd.ms-excel (так Excel регистрирует CSV в Windows) и
# application/octet-stream. Определять тип только по расширению нельзя:
# у документа в Telegram имя файла может быть без расширения.
CSV_MIME_TYPES = (
    "text/csv",
    "text/comma-separated-values",
    "application/csv",
    "application/vnd.ms-excel",
    "application/msexcel",
)
XLSX_MIME_TYPES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel.sheet.macroenabled.12",
)


def _resolve_member(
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


def _resolve_edit_target(
    session: Session, identity: UserIdentity, scope: ScheduleEditScope
) -> tuple[User, Group, int | None]:
    """Кого и в какой области можно править: (user, group, user_id области).

    user_id=None — общее расписание группы, доступное только владельцу (403).
    user_id=<id> — личное расписание запрашивающего, доступное любому
    участнику (владелец тоже ведёт своё).

    Права живут здесь, а не в CRUD: CRUD не знает про роли, он лишь пишет в
    указанную область.
    """
    user, group = _resolve_member(session, identity)
    if scope == "group":
        if group.owner_user_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="Only the group owner can change the group schedule",
            )
        return user, group, None
    return user, group, user.id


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
        lesson_number=entry.lesson_number,
        lesson_time=entry.lesson_time,
        room=entry.room,
        teacher=entry.teacher,
    )


def _to_schedule_out_list(entries: list[ScheduleEntry]) -> list[ScheduleEntryOut]:
    """Сериализовать слоты до commit: после него объекты просрочены."""
    return [_to_schedule_out(entry) for entry in entries]


def _known_subjects(session: Session, group_id: int) -> list[str]:
    return list(
        session.scalars(select(Subject.name).where(Subject.group_id == group_id))
    )


def _rebind_group_homework_after_schedule_change(
    session: Session, group_id: int
) -> int:
    """Подтянуть старые ДЗ под новое ОБЩЕЕ расписание (Шаг 18).

    Вызывается ТОЛЬКО для `scope == "group"` и только после сохранения
    слотов. Личное расписание не имеет права менять задания группы, поэтому
    для personal/copy/clear функция не вызывается никогда.

    Шаги:
    1. `get_rebind_candidates` — задания без предмета или с предметом вне
       общего расписания, плюс сами предметы расписания;
    2. `match_homework_subjects` — LLM сопоставляет их (только при уверенном
       смысловом совпадении);
    3. `apply_homework_subject_rebind` — запись предмета и пересчёт плавающих
       сроков;
    4. `sync_floating_deadlines_for_group` — кэш сроков у остальных заданий.

    Ошибки LLM не роняют сохранение расписания: расписание — главное, а
    перепривязка — улучшение. Сбой логируется WARNING и даёт 0.
    """
    rebound = 0
    candidates, schedule_subjects = crud.get_rebind_candidates(session, group_id)

    if candidates and schedule_subjects:
        subject_names = [subject.name for subject in schedule_subjects]
        items = [
            {
                "id": item.id,
                "subject": item.subject.name if item.subject is not None else None,
                "description": item.description or "",
            }
            for item in candidates
        ]
        try:
            matches = match_homework_subjects(items, subject_names)
        except (LLMUnavailableError, LLMParsingError) as exc:
            logger.warning(
                "Homework rebind skipped after schedule change: group_id=%s "
                "candidates=%s error=%s",
                group_id,
                len(candidates),
                getattr(exc, "reason", exc),
            )
            matches = {}

        if matches:
            subject_id_by_name = {
                subject.name.strip().casefold(): subject.id
                for subject in schedule_subjects
            }
            resolved = {
                homework_id: subject_id_by_name[name.strip().casefold()]
                for homework_id, name in matches.items()
                if name.strip().casefold() in subject_id_by_name
            }
            if resolved:
                rebound = crud.apply_homework_subject_rebind(
                    session, group_id, resolved
                )

    crud.sync_floating_deadlines_for_group(session, group_id)
    return rebound


def _call_llm(func, *args, **kwargs):
    """Вызвать LLM-функцию и перевести её ошибки в HTTP-коды.

    503 — модель недоступна (после ретраев 503/429 или сетевого обрыва);
    502 — ответ пришёл, но не разобрался. Те же коды, что в homework.py:
    клиент не должен различать «расписание» и «задание» по типу ошибки.

    Причина пишется в лог `miracle.schedule` (WARNING/ERROR): HTTP-код для
    клиента один, а причины разные — неверная модель, огромный промпт,
    битая картинка. Без лога их не различить.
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


def _filename_extension(filename: str | None) -> str:
    name = (filename or "").strip().lower()
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[1]


def _image_mime_type(mime_type: str | None, filename: str | None) -> str | None:
    """Mime изображения: сначала заявленный, затем угаданный по расширению."""
    normalized = (mime_type or "").strip().lower()
    if normalized in SUPPORTED_IMAGE_MIME_TYPES:
        return normalized
    return IMAGE_EXTENSION_MIME_TYPES.get(_filename_extension(filename))


def _table_extension(mime_type: str | None, filename: str | None) -> str:
    """Решение, чем читать таблицу: ('.csv', '.xlsx', '.xls') или ''.

    Сначала расширение имени, затем mime. `.xls` возвращается отдельно:
    роутер отдаёт для него понятный 400 («пересохраните в .xlsx»), а не
    общее «неизвестный формат».
    """
    extension = _filename_extension(filename)
    if extension in SUPPORTED_TABLE_EXTENSIONS or extension == ".xls":
        return extension

    normalized = (mime_type or "").strip().lower()
    # application/vnd.ms-excel — это и CSV, и старый .xls; расширение уже
    # проверено выше, поэтому здесь трактуем как CSV (частая подача от Telegram).
    if normalized in CSV_MIME_TYPES:
        return ".csv"
    if normalized in XLSX_MIME_TYPES:
        return ".xlsx"
    return ""


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Габариты фото для INFO-лога: без них непонятно, что именно прислали."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # noqa: BLE001 — только для лога, разбор всё равно ниже
        return None


def _decode_file_base64(encoded: str, *, label: str = "file_base64") -> bytes:
    """Декодировать base64 файла, проверив валидность и размер.

    `label` — как назвать файл в сообщении об ошибке (для массива `files`
    важно понимать, какой именно файл не прошёл).
    """
    try:
        data = base64.b64decode(encoded or "", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"{label} is not valid base64"
        ) from exc

    if not data:
        raise HTTPException(status_code=400, detail=f"File in {label} is empty")
    if len(data) > MAX_SCHEDULE_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                f"File is too large; maximum is {MAX_SCHEDULE_FILE_BYTES} bytes"
            ),
        )
    return data


@dataclass
class _DraftSources:
    """Собранные источники одного черновика расписания (Шаг 22.1).

    Текст и таблицы идут в LLM текстом, фото — отдельными частями запроса.
    Всё это — ОДНО расписание: модель получает все части за один вызов.
    """

    raw_text: str | None = None
    tables: list[tuple[str, str]] = field(default_factory=list)
    images: list[tuple[bytes, str]] = field(default_factory=list)

    @property
    def file_count(self) -> int:
        return len(self.tables) + len(self.images)


def _draft_files(payload: ScheduleDraftRequest) -> list[ScheduleDraftFile]:
    """Все файлы черновика: массив `files` + legacy-одиночный file_base64.

    Старый контракт (один файл в полях file_base64/filename/mime_type)
    обрабатывается ровно как список из одного файла — клиенты бота и Mini App
    продолжают работать без изменений.
    """
    files = list(payload.files or [])
    legacy_base64 = (payload.file_base64 or "").strip()
    if legacy_base64:
        files.append(
            ScheduleDraftFile(
                file_base64=legacy_base64,
                filename=payload.filename,
                mime_type=payload.mime_type,
            )
        )
    return files


def _collect_draft_sources(
    group: Group, payload: ScheduleDraftRequest
) -> _DraftSources:
    """Собрать источники черновика: текст, таблицы и подготовленные фото.

    Любая ошибка пользовательского ввода (битый base64, старый .xls, битая
    картинка, неподдерживаемый mime) — HTTP 400. Запрос с нечитаемым файлом
    не должен выглядеть как внутренний сбой сервера.
    """
    sources = _DraftSources(raw_text=(payload.raw_text or "").strip() or None)
    files = _draft_files(payload)

    if len(files) > MAX_SCHEDULE_DRAFT_FILES:
        raise HTTPException(
            status_code=400,
            detail=(
                "Too many files; maximum is "
                f"{MAX_SCHEDULE_DRAFT_FILES} files per request"
            ),
        )
    if sources.raw_text is None and not files:
        raise HTTPException(
            status_code=400,
            detail="Schedule draft requires raw_text or at least one file",
        )

    for index, file in enumerate(files, start=1):
        label = f"files[{index}].file_base64"
        data = _decode_file_base64(file.file_base64, label=label)
        filename = (file.filename or "").strip()
        mime_type = (file.mime_type or "").strip().lower()
        extension = _filename_extension(filename)

        logger.info(
            "Schedule draft file: group_id=%s index=%s filename=%r "
            "mime_type=%r size=%s bytes schedule_mode=%s",
            group.id,
            index,
            filename,
            mime_type,
            len(data),
            group.schedule_mode,
        )

        image_mime = _image_mime_type(file.mime_type, filename)
        if image_mime is not None:
            # Подготовка (EXIF, 1800 px, RGB-JPEG) — здесь, а не в LLM-слое:
            # в `parse_schedule_sources` уходят уже готовые к отправке байты.
            try:
                prepared, prepared_mime = _prepare_image_for_llm(
                    data, image_mime
                )
            except ValueError as exc:
                logger.warning(
                    "Schedule draft image rejected: filename=%r mime=%s "
                    "size=%s error=%s",
                    filename,
                    image_mime,
                    len(data),
                    exc,
                )
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            logger.info(
                "Schedule draft image: filename=%r mime=%s dimensions=%s "
                "prepared_mime=%s size=%s",
                filename,
                image_mime,
                _image_dimensions(data),
                prepared_mime,
                len(prepared),
            )
            sources.images.append((prepared, prepared_mime))
            continue

        table_extension = _table_extension(file.mime_type, filename)
        if table_extension in SUPPORTED_TABLE_EXTENSIONS:
            # Расширение приводим к решённому: у документа без имени в
            # Telegram тип определяется по mime, а читалке нужно расширение.
            table_filename = (
                filename
                if _table_extension(None, filename) == table_extension
                else f"schedule{table_extension}"
            )
            try:
                text = extract_text_from_table(data, table_filename)
            except ValueError as exc:
                logger.warning(
                    "Schedule draft table rejected: filename=%r mime=%r "
                    "size=%s error=%s",
                    filename,
                    mime_type,
                    len(data),
                    exc,
                )
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            logger.info(
                "Schedule draft table extracted: filename=%r text_length=%s",
                filename,
                len(text),
            )
            sources.tables.append((filename or table_filename, text))
            continue

        if table_extension == ".xls":
            logger.warning(
                "Schedule draft rejected .xls: filename=%r mime=%r",
                filename,
                mime_type,
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    "Формат .xls не поддерживается, пересохраните файл "
                    "в .xlsx или .csv"
                ),
            )

        logger.warning(
            "Schedule draft unsupported file: filename=%r mime=%r extension=%r",
            filename,
            mime_type,
            extension,
        )
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported file format; expected an image "
                "(jpeg/png/webp), CSV or XLSX"
            ),
        )

    return sources


@router.get("", response_model=list[ScheduleEntryOut])
def list_schedule_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    scope: ScheduleScope = "effective",
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[ScheduleEntryOut]:
    """Расписание: доступно любому участнику (не только владельцу).

    scope="effective" (по умолчанию) — что реально действует у запрашивающего:
    личное расписание, иначе общее. scope="group" — только общее,
    scope="personal" — только личное (может быть пустым).
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user, group = _resolve_member(session, identity)

    if scope == "group":
        entries = crud.list_schedule(session, group.id, user_id=None)
    elif scope == "personal":
        entries = crud.list_schedule(session, group.id, user_id=user.id)
    else:
        entries = crud.list_schedule(
            session, group.id, user_id=user.id, effective=True
        )
    return _to_schedule_out_list(entries)


@router.post("", response_model=ScheduleEntryOut)
def add_schedule_entry_endpoint(
    payload: ScheduleEntryCreateRequest,
    response: Response,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> ScheduleEntryOut:
    """Добавить предмет в расписание дня.

    scope="group" — только владелец группы, scope="personal" — любой участник
    в своё личное расписание.

    Повтор того же (weekday, subject, week_type) больше не схлопывается
    (Шаг 22.1): в вузе один предмет в один день бывает дважды — лекция и
    практика, две пары подряд, разные подгруппы. Отличают такие пары номер,
    время, аудитория и преподаватель; дубли удаляются точечно по id.
    Предмет ищется/создаётся регистронезависимо (`get_or_create_subject`),
    поэтому «  математика  » попадает в уже существующую «Математика».

    Слоты "odd"/"even" допустимы только в режиме "biweekly": в "weekly" они
    не участвуют в расчёте дедлайна, и молча проигнорированный слот выглядел
    бы как поломка автодедлайна. Режим и чётность общие для группы, поэтому
    правило одинаково для обеих областей.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    _user, group, target_user_id = _resolve_edit_target(
        session, identity, payload.scope
    )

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

    entry = crud.add_schedule_entry(
        session,
        group.id,
        payload.weekday,
        subject.id,
        payload.week_type,
        user_id=target_user_id,
        lesson_number=payload.lesson_number,
        lesson_time=payload.lesson_time,
        room=payload.room,
        teacher=payload.teacher,
    )
    # Перепривязка старых ДЗ — только для ОБЩЕГО расписания: личный слот
    # участника не имеет права менять задания группы.
    if target_user_id is None:
        rebound = _rebind_group_homework_after_schedule_change(session, group.id)
        response.headers["X-Rebound-Homework-Count"] = str(rebound)
    session.commit()
    session.refresh(entry)
    return _to_schedule_out(entry)


@router.post("/delete")
def delete_schedule_entry_endpoint(
    payload: ScheduleEntryDeleteRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    """Удалить слот расписания своей области.

    scope="group" — только владелец, scope="personal" — любой участник.
    Слот ищется вместе с областью: личный запрос не может снести общий слот
    (и наоборот), поэтому чужой/не свой слот неотличим от несуществующего.

    POST, а не DELETE — по образцу `POST /groups/leave`: в клиенте бота
    используется один простой метод вместо набора HTTP-глаголов.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    _user, group, target_user_id = _resolve_edit_target(
        session, identity, payload.scope
    )

    deleted = crud.delete_schedule_entry(
        session, group.id, payload.entry_id, user_id=target_user_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Schedule entry not found")

    session.commit()
    return {"deleted": True}


@router.post("/mode", response_model=ScheduleModeOut)
def update_schedule_mode_endpoint(
    payload: ScheduleModeUpdateRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> ScheduleModeOut:
    """Переключить режим расписания группы ("weekly" / "biweekly").

    Только владелец. Включение biweekly требует чётности: либо она уже
    сохранена в группе (parity_anchor), либо приходит в current_week_parity.
    Эту проверку делает CRUD (`ValueError`) — здесь она превращается в 400.

    Переход на "weekly" не удаляет ни слоты, ни якорь: возврат в biweekly не
    должен требовать повторного ввода чётности (см. 13.1).
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_member(session, identity)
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


@router.post("/personal/copy", response_model=list[ScheduleEntryOut])
def copy_personal_schedule_endpoint(
    payload: PersonalScheduleRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[ScheduleEntryOut]:
    """Скопировать общее расписание группы в своё личное.

    Доступно любому участнику. Текущие личные слоты заменяются копией
    (повторный вызов идемпотентен), общее расписание не меняется. Пустое общее
    расписание — 400: копировать нечего, и молча стереть личное было бы
    неожиданно.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_member(session, identity)

    if not crud.has_group_schedule(session, group.id):
        raise HTTPException(status_code=400, detail="Group schedule is empty")

    entries = crud.copy_group_schedule_to_personal(session, group.id, user.id)
    result = _to_schedule_out_list(entries)
    session.commit()
    return result


@router.post("/personal/clear")
def clear_personal_schedule_endpoint(
    payload: PersonalScheduleRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, int]:
    """Сбросить личное расписание участника.

    Доступно любому участнику. Удаляются только личные слоты: общее
    расписание группы не трогается, и после сброса участник снова живёт по
    нему (scope="effective").
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user, group = _resolve_member(session, identity)

    deleted_count = crud.clear_personal_schedule(session, group.id, user.id)
    session.commit()
    return {"deleted_count": deleted_count}


@router.post("/draft", response_model=ScheduleDraftOut)
def draft_schedule_endpoint(
    payload: ScheduleDraftRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> ScheduleDraftOut:
    """Разобрать расписание из текста и/или файлов. В БД НИЧЕГО не пишется.

    Шаг 22.1: источников может быть несколько — свободный текст и до 10
    файлов (фото/CSV/XLSX). Все части считаются ОДНИМ расписанием и уходят
    в LLM одним запросом: расписание вуза часто приходит листами или
    отдельными фото чётной/нечётной недели.

    Ни `commit`, ни `flush`, ни `get_or_create_subject`: предметы только
    ищутся среди существующих (`find_subject_by_name`), а новые попадают в
    `new_subjects`, чтобы бот спросил подтверждение. Запись появляется лишь
    в `POST /schedule/bulk`.

    Доступ проверяется как для правки выбранной области: чужой не-владелец не
    должен даже готовить импорт в общее расписание.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    _user, group, _target_user_id = _resolve_edit_target(
        session, identity, payload.scope
    )
    known_subjects = _known_subjects(session, group.id)

    sources = _collect_draft_sources(group, payload)
    logger.info(
        "Schedule draft sources: group_id=%s files=%s tables=%s images=%s "
        "raw_text_length=%s schedule_mode=%s",
        group.id,
        sources.file_count,
        len(sources.tables),
        len(sources.images),
        len(sources.raw_text or ""),
        group.schedule_mode,
    )

    parsed = _call_llm(
        parse_schedule_sources,
        raw_text=sources.raw_text,
        extracted_tables=sources.tables or None,
        images=sources.images or None,
        known_subjects=known_subjects,
        schedule_mode=group.schedule_mode,
        fixed_weekday=payload.fixed_weekday,
    )
    logger.info(
        "Schedule draft parsed: group_id=%s files=%s slots=%s",
        group.id,
        sources.file_count,
        len(parsed.slots),
    )

    slots: list[ScheduleDraftSlotOut] = []
    new_subjects: list[str] = []
    for slot in parsed.slots:
        existing = crud.find_subject_by_name(session, group.id, slot.subject)
        is_new = existing is None
        if is_new and slot.subject not in new_subjects:
            new_subjects.append(slot.subject)
        slots.append(
            ScheduleDraftSlotOut(
                weekday=slot.weekday,
                subject=slot.subject,
                week_type=slot.week_type,
                is_new_subject=is_new,
                lesson_number=slot.lesson_number,
                lesson_time=slot.lesson_time,
                room=slot.room,
                teacher=slot.teacher,
            )
        )

    return ScheduleDraftOut(
        slots=slots,
        new_subjects=new_subjects,
        schedule_mode=group.schedule_mode,
    )


@router.post("/bulk", response_model=list[ScheduleEntryOut])
def bulk_save_schedule_endpoint(
    payload: ScheduleBulkSaveRequest,
    response: Response,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[ScheduleEntryOut]:
    """Сохранить пачку слотов (подтверждение импорта) в выбранной области.

    Вся валидация — до первой записи: пустой список, пустой предмет и odd/even
    в режиме "weekly" отклоняются, ничего не оставив в БД. `replace=True`
    заменяет только свою область.
    """
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    _user, group, target_user_id = _resolve_edit_target(
        session, identity, payload.scope
    )

    if not payload.slots:
        raise HTTPException(status_code=400, detail="Slots list is empty")

    for slot in payload.slots:
        if not slot.subject.strip():
            raise HTTPException(status_code=400, detail="Subject name must not be empty")
        if (
            group.schedule_mode != crud.SCHEDULE_MODE_BIWEEKLY
            and slot.week_type != crud.WEEK_TYPE_EVERY
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Week type other than 'every' requires the biweekly schedule; "
                    "switch the group to biweekly first"
                ),
            )

    resolved_slots: list[crud.ScheduleSlotInput] = []
    for slot in payload.slots:
        subject = crud.get_or_create_subject(session, group, slot.subject)
        if subject is None:
            raise HTTPException(
                status_code=400, detail="Subject name must not be empty"
            )
        resolved_slots.append(
            crud.ScheduleSlotInput(
                weekday=slot.weekday,
                subject_id=subject.id,
                week_type=slot.week_type,
                lesson_number=slot.lesson_number,
                lesson_time=slot.lesson_time,
                room=slot.room,
                teacher=slot.teacher,
            )
        )

    entries = crud.bulk_save_schedule(
        session,
        group.id,
        resolved_slots,
        user_id=target_user_id,
        replace=payload.replace,
    )
    result = _to_schedule_out_list(entries)
    # Перепривязка старых ДЗ — только при правке ОБЩЕГО расписания.
    if target_user_id is None:
        rebound = _rebind_group_homework_after_schedule_change(session, group.id)
        response.headers["X-Rebound-Homework-Count"] = str(rebound)
    session.commit()
    return result
