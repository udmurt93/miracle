from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class GroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_chat_id: int
    name: str | None
    created_at: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int
    full_name: str | None
    group_id: int
    is_starosta: bool
    created_at: datetime


class SubjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    group_id: int
    name: str
    created_at: datetime


class HomeworkCreate(BaseModel):
    telegram_chat_id: int
    telegram_user_id: int
    user_full_name: str | None = None
    raw_text: str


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
