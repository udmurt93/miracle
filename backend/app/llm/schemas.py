from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class ParsedHomework(BaseModel):
    subject: str | None
    description: str
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None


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
