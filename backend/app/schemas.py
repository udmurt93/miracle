from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class CreateGroupRequest(BaseModel):
    telegram_user_id: int
    full_name: str | None = None


class GroupStatusOut(BaseModel):
    """Статус группы глазами конкретного пользователя (для онбординга бота).

    Ответ несёт роль и право публикации именно запросившего: боту не нужно
    отдельно спрашивать /users/me.
    """

    id: int
    invite_code: str
    posting_policy: str
    is_owner: bool
    can_post: bool


class JoinGroupRequest(BaseModel):
    telegram_user_id: int
    full_name: str | None = None
    invite_code: str


class LeaveGroupRequest(BaseModel):
    telegram_user_id: int


class RegisterUserRequest(BaseModel):
    telegram_user_id: int
    full_name: str | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int
    full_name: str | None
    # Пользователь может существовать вне группы: group_id бывает None.
    group_id: int | None
    can_post: bool
    created_at: datetime


class MemberOut(BaseModel):
    """Участник группы глазами владельца (для управления правами из бота).

    can_post — фактическая возможность публиковать: у владельца она есть всегда,
    даже если его собственный флаг сброшен.
    """

    telegram_user_id: int
    full_name: str | None
    is_owner: bool
    can_post: bool


class SetMemberPermissionRequest(BaseModel):
    requester_telegram_user_id: int
    target_telegram_user_id: int
    can_post: bool


class SetPolicyRequest(BaseModel):
    requester_telegram_user_id: int
    policy: str


class SubjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    group_id: int
    name: str
    created_at: datetime


class ScheduleEntryCreateRequest(BaseModel):
    """Добавить предмет в расписание дня. Менять расписание может только владелец."""

    telegram_user_id: int
    # 0 = понедельник … 6 = воскресенье: диапазон проверяется схемой (422),
    # а не констрейнтом БД — валидация живёт в сервисном слое.
    weekday: int = Field(ge=0, le=6)
    subject: str


class ScheduleEntryDeleteRequest(BaseModel):
    telegram_user_id: int
    entry_id: int


class ScheduleEntryOut(BaseModel):
    """Слот расписания: предмет отдаётся строкой, как в HomeworkOut."""

    id: int
    weekday: int
    subject: str


class HomeworkDraftRequest(BaseModel):
    """Черновой разбор сообщения: пользователь ещё не подтвердил задание."""

    telegram_user_id: int
    raw_text: str
    clarifications: list[str] = []


class HomeworkDraftOut(BaseModel):
    """Результат разбора. Это черновик: в БД по нему ничего не записано."""

    subject: str | None
    description: str | None
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None
    is_duplicate: bool = False
    # id существующего задания, если черновик — его дубликат. Нужен, чтобы
    # подтверждение вернуло существующую запись, а не создало вторую.
    duplicate_of_id: int | None = None
    duplicate_description: str | None = None
    # True, если срок подставлен кодом по расписанию группы, а не взят из
    # сообщения пользователя (тогда бот должен объяснить, откуда дата).
    deadline_from_schedule: bool = False


class HomeworkConfirmRequest(BaseModel):
    """Подтверждённый черновик: сохраняем как есть, LLM не вызывается."""

    telegram_user_id: int
    raw_text: str
    subject: str | None
    description: str | None
    deadline: date | None
    duplicate_of_id: int | None = None


class HomeworkOut(BaseModel):
    id: int
    subject: str | None
    description: str | None
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None
    created_at: datetime
    completed_by: list[int]
    is_duplicate: bool = False
