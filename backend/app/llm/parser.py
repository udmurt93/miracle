from __future__ import annotations

from datetime import date

from google import genai
from google.genai import types
from pydantic import ValidationError

from backend.app.llm.client import get_llm_client
from backend.app.llm.schemas import ParsedHomework

DEFAULT_MODEL = "gemini-3.1-flash-lite"


class LLMParsingError(Exception):
    """Raised when the LLM response cannot be turned into ParsedHomework."""

    def __init__(self, raw_response: str, reason: str) -> None:
        self.raw_response = raw_response
        self.reason = reason
        super().__init__(f"{reason}. Raw response: {raw_response!r}")


def _build_system_prompt(known_subjects: list[str], today: date) -> str:
    subjects_text = ", ".join(known_subjects) if known_subjects else "(список пуст)"
    return (
        "Ты помощник, который превращает сообщение старосты студенческой группы "
        "в структурированное домашнее задание. "
        f"Вот список предметов этой группы: {subjects_text}. "
        "Если задание явно относится к одному из них — используй ТОЧНО то же "
        "написание. Если предмет новый — верни его в разумной короткой форме. "
        "Если из текста нельзя понять предмет — верни subject=null и "
        "needs_clarification=true с вопросом что уточнить. "
        f"Сегодняшняя дата: {today.isoformat()} — используй её, чтобы посчитать "
        "deadline, если в тексте есть относительная дата ('через неделю', "
        "'до пятницы'). Если дедлайн не указан или не вычислим — верни "
        "deadline=null, это НЕ повод для needs_clarification."
    )


def parse_homework_text(
    raw_text: str,
    known_subjects: list[str],
    today: date,
    client: genai.Client | None = None,
) -> ParsedHomework:
    if client is None:
        client = get_llm_client()

    response = client.models.generate_content(
        model=DEFAULT_MODEL,
        contents=raw_text,
        config=types.GenerateContentConfig(
            system_instruction=_build_system_prompt(known_subjects, today),
            response_mime_type="application/json",
            response_schema=ParsedHomework,
        ),
    )

    raw_response = response.text or ""
    if not raw_response:
        raise LLMParsingError(raw_response, "LLM returned an empty response")

    try:
        return ParsedHomework.model_validate_json(raw_response)
    except ValidationError as exc:
        raise LLMParsingError(
            raw_response, f"LLM response failed validation: {exc}"
        ) from exc
