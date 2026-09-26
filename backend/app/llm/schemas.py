from datetime import date

from pydantic import BaseModel


class ParsedHomework(BaseModel):
    subject: str | None
    description: str
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None


class DuplicateCheckResult(BaseModel):
    duplicate_of_id: int | None
