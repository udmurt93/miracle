from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class ParsedHomework(BaseModel):
    subject: str | None
    description: str
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None


class HomeworkEditPatch(BaseModel):
    """Правка существующего задания, извлечённая из свободного текста.

    Семантика «не трогали»: модель возвращает ТОЛЬКО изменяемые поля, поэтому
    None (и отсутствие поля в ответе) значит «оставить как есть». Явный
    `deadline=None` при непустом текущем сроке — единственный способ снять
    срок; роутер отличает его от «поля не было» через `model_fields_set`.

    needs_clarification=True — просьба неоднозначна: patch не применяется
    частично, роутер отбрасывает все поля и показывает один вопрос.
    """

    subject: str | None = None
    description: str | None = None
    deadline: date | None = None
    deadline_from_schedule: bool | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None


class DuplicateCheckResult(BaseModel):
    duplicate_of_id: int | None


class ParsedScheduleSlot(BaseModel):
    """Одна пара расписания, распознанная моделью.

    weekday: 0 = понедельник … 6 = воскресенье (как в БД и API расписания).
    week_type: every — каждую неделю, odd/even — только нечётная/чётная.

    lesson_number/lesson_time/room/teacher (Шаг 22.1) — детали пары.
    Все четыре поля опциональны и остаются None, если данных не было во
    входе: модель не имеет права придумывать время, номер пары, аудиторию
    или фамилию. Валидацию диапазона номера делает нормализация кодом, а не
    pydantic: неверный номер не должен ронять весь разбор в LLMParsingError.
    """

    # ge/le дают 422-подобное поведение при валидации ответа модели: слот с
    # днём вне диапазона не станет «странной датой», а упадёт в LLMParsingError.
    weekday: int = Field(..., ge=0, le=6)
    subject: str
    week_type: Literal["every", "odd", "even"] = "every"
    lesson_number: int | None = None
    lesson_time: str | None = None
    room: str | None = None
    teacher: str | None = None


class ParsedSchedule(BaseModel):
    slots: list[ParsedScheduleSlot] = []


class SubjectMatchCandidate(BaseModel):
    """Одно старое задание, сопоставленное с предметом из расписания.

    matched_subject=None — модель не нашла уверенного совпадения (или задание
    постороннее): такое задание остаётся с прежним предметом.
    """

    homework_id: int
    matched_subject: str | None = None


class SubjectMatchResult(BaseModel):
    matches: list[SubjectMatchCandidate] = []


class HomeworkSearchRanking(BaseModel):
    """Переранжирование результатов поиска: только id кандидатов (Шаг 29.7).

    ordered_ids — id кандидатов, которые реально подходят запросу по смыслу,
    в порядке убывания релевантности. Пустой список — ничего не подошло.
    id вне списка кандидатов, дубли и выдуманные id отбрасываются кодом.
    """

    ordered_ids: list[int] = []
