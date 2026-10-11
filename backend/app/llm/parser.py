from __future__ import annotations

from datetime import date

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from backend.app.llm.client import get_llm_client
from backend.app.llm.schemas import DuplicateCheckResult, ParsedHomework

DEFAULT_MODEL = "gemini-3.1-flash-lite"

# Временные ошибки Gemini, которые имеет смысл повторять:
# 503 UNAVAILABLE и 429 RESOURCE_EXHAUSTED.
# В google-genai 2.25 класс исключения выбирается по HTTP-статусу
# (4xx -> ClientError, 5xx -> ServerError), поэтому 429 приходит как
# ClientError, а не ServerError. Ориентируемся на код, а не только на тип.
RETRYABLE_STATUS_CODES = (503, 429)

MAX_TRANSIENT_ATTEMPTS = 3


def _is_transient_gemini_error(exc: BaseException) -> bool:
    """True только для временных ошибок Gemini (503/429).

    400/401/403 — постоянные (плохой запрос, неверный ключ): их повторять
    бессмысленно, поэтому они сюда не попадают.
    """
    return (
        isinstance(exc, genai_errors.APIError)
        and exc.code in RETRYABLE_STATUS_CODES
    )


_transient_retry = retry(
    # reraise=True — после последней попытки поднимаем исходную ошибку,
    # а не tenacity.RetryError, чтобы отличить её причину.
    reraise=True,
    stop=stop_after_attempt(MAX_TRANSIENT_ATTEMPTS),
    # Экспоненциальная задержка: 1s, 2s (и 4s, если попыток станет больше).
    wait=wait_exponential(multiplier=1, min=1, max=4),
    retry=retry_if_exception(_is_transient_gemini_error),
)


def _retry_transient(func):
    """Общий декоратор: повторять функцию на временных ошибках Gemini (503/429).

    Используется и парсером ДЗ, и проверкой дубликатов, чтобы retry-политика
    (3 попытки, экспоненциальная задержка, только 503/429) была ровно одна.
    """
    return _transient_retry(func)

DEFAULT_CLARIFICATION_QUESTION = (
    "Не могу понять, к какому предмету относится это задание. "
    "Уточните, пожалуйста, предмет."
)


def _enforce_clarification_contract(parsed: ParsedHomework) -> ParsedHomework:
    """Гарантировать связку «нет предмета → нужно уточнение».

    Промпт просит модель так делать, но модель не обязана это соблюдать.
    Если subject=None, а needs_clarification=False — доисправляем ответ кодом.
    """
    if parsed.subject is not None or parsed.needs_clarification:
        return parsed

    question = parsed.clarification_question or DEFAULT_CLARIFICATION_QUESTION
    return parsed.model_copy(
        update={"needs_clarification": True, "clarification_question": question}
    )


class LLMParsingError(Exception):
    """Raised when the LLM response cannot be turned into ParsedHomework."""

    def __init__(self, raw_response: str, reason: str) -> None:
        self.raw_response = raw_response
        self.reason = reason
        super().__init__(f"{reason}. Raw response: {raw_response!r}")


class LLMUnavailableError(Exception):
    """Raised when Gemini stays unavailable after all transient retries.

    Отличается от LLMParsingError: здесь модель не смогла ответить из-за
    временной недоступности (503/429), а не вернула мусор.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _build_clarifications_block(raw_text: str, clarifications: list[str]) -> str:
    """Блок промпта для повторного разбора: исходное сообщение + уточнения."""
    numbered = "; ".join(
        f"{index}. {text}" for index, text in enumerate(clarifications, start=1)
    )
    return (
        " Это повторный разбор: пользователь уже отправлял сообщение и теперь "
        f"уточнил его. Исходное сообщение: '{raw_text}'. "
        f"Уточнения пользователя: {numbered}. "
        "Учитывай исходное сообщение и уточнения ВМЕСТЕ: уточнение может быть "
        "неполным (например, только предмет или только дата) — недостающее "
        "бери из исходного сообщения, а сказанное в уточнении считай "
        "приоритетным. Если и после уточнений предмет непонятен — верни "
        "subject=null и needs_clarification=true."
    )


def _build_system_prompt(
    known_subjects: list[str],
    today: date,
    raw_text: str,
    clarifications: list[str] | None = None,
) -> str:
    subjects_text = ", ".join(known_subjects) if known_subjects else "(список пуст)"
    prompt = (
        "Ты помощник, который превращает сообщение старосты студенческой группы "
        "в структурированное домашнее задание. "
        f"Вот список предметов этой группы: {subjects_text}. "
        "Предмет возвращай в общепринятой ОБЩЕЙ форме и в каноническом "
        "написании (первая буква заглавная): так, как предмет назвал "
        "пользователь, но без сужения. "
        "НЕ сужай и НЕ достраивай предмет: разговорные и сокращённые названия "
        "раскрывай в общее название предмета — 'математика' и 'матан' — это "
        "'Математика', 'русский' — 'Русский язык', 'физра' — 'Физкультура'. "
        "Узкие вузовские специализации ('Математический анализ', 'Дискретная "
        "математика') допустимы ТОЛЬКО если пользователь назвал их сам. "
        "Список предметов группы — подсказка ТОЛЬКО про написание уже "
        "выбранного тобой предмета: бери название из списка, только если это "
        "тот же предмет ТОЙ ЖЕ общности. Он НЕ влияет на выбор предмета: если "
        "в списке есть лишь более узкое название, верни общее, а не узкое — "
        "наличие в списке 'Математический анализ' не превращает 'матан' "
        "в 'Математический анализ'. "
        "Список предметов группы НЕ закрытый: если предмет новый (его в списке "
        "нет) — это нормально, верни его в разумной короткой форме, а не "
        "отказывайся и не проси уточнение только из-за отсутствия в списке. "
        "Если из текста нельзя понять предмет — верни subject=null и "
        "needs_clarification=true с вопросом что уточнить. "
        f"Сегодняшняя дата: {today.isoformat()} — используй её, чтобы посчитать "
        "deadline, если в тексте есть относительная дата ('через неделю', "
        "'до пятницы'). Если дедлайн не указан или не вычислим — верни "
        "deadline=null, это НЕ повод для needs_clarification. "
        "Примеры: 'математика стр 5' → subject='Математика'; 'матан номер 5 и 6 "
        "до пятницы' → subject='Математика' (даже если в списке группы есть "
        "'Математический анализ'); 'русский упражнение 12' → "
        "subject='Русский язык'; 'физра' → subject='Физкультура'."
    )
    if clarifications:
        prompt += _build_clarifications_block(raw_text, clarifications)
    return prompt


@_retry_transient
def _generate_with_retry(
    client: genai.Client,
    raw_text: str,
    known_subjects: list[str],
    today: date,
    clarifications: list[str] | None = None,
):
    """Вызвать Gemini с повтором на временных ошибках (503/429).

    Постоянные ошибки (400/401/403) оборачиваются в LLMUnavailableError сразу,
    без повторов. После MAX_TRANSIENT_ATTEMPTS временные ошибки поднимаются
    как исходный google.genai.errors.APIError (reraise=True).
    """
    try:
        return client.models.generate_content(
            model=DEFAULT_MODEL,
            contents=raw_text,
            config=types.GenerateContentConfig(
                system_instruction=_build_system_prompt(
                    known_subjects, today, raw_text, clarifications
                ),
                response_mime_type="application/json",
                response_schema=ParsedHomework,
            ),
        )
    except genai_errors.APIError as exc:
        if _is_transient_gemini_error(exc):
            raise
        raise LLMUnavailableError(
            f"Gemini API error {exc.code} {exc.status}: {exc.message}"
        ) from exc


def parse_homework_text(
    raw_text: str,
    known_subjects: list[str],
    today: date,
    clarifications: list[str] | None = None,
    client: genai.Client | None = None,
) -> ParsedHomework:
    """Разобрать сообщение в структурированное ДЗ.

    clarifications — уточнения пользователя к этому же сообщению (повторный
    разбор). Пустой список или None → обычный разбор без блока уточнений.
    """
    if client is None:
        client = get_llm_client()

    try:
        response = _generate_with_retry(
            client, raw_text, known_subjects, today, clarifications
        )
    except genai_errors.APIError as exc:
        # Здесь остаются только временные ошибки, исчерпавшие все попытки:
        # постоянные уже превращены в LLMUnavailableError внутри.
        raise LLMUnavailableError(
            f"Gemini API error {exc.code} {exc.status}: {exc.message}"
        ) from exc

    raw_response = response.text or ""
    if not raw_response:
        raise LLMParsingError(raw_response, "LLM returned an empty response")

    try:
        parsed = ParsedHomework.model_validate_json(raw_response)
    except ValidationError as exc:
        raise LLMParsingError(
            raw_response, f"LLM response failed validation: {exc}"
        ) from exc

    return _enforce_clarification_contract(parsed)


def _build_duplicate_prompt(raw_text: str, candidates: list[dict]) -> str:
    candidates_text = "; ".join(
        f"id={candidate['id']}, текст={candidate['raw_text']!r}"
        for candidate in candidates
    )
    return (
        "Ты проверяешь, не является ли новое сообщение дубликатом уже "
        "существующего домашнего задания по тому же предмету. "
        f"Вот существующие задания (id и как они были сформулированы): "
        f"{candidates_text}. Новое сообщение: '{raw_text}'. "
        "Если оно описывает РОВНО ТО ЖЕ САМОЕ задание (возможно, другими "
        "словами, от другого человека) — верни duplicate_of_id с id этого "
        "задания. Если это новое или заметно другое задание по этому же "
        "предмету — верни null. Будь консервативен: если не уверен — считай, "
        "что это НЕ дубликат."
    )


@_retry_transient
def _check_duplicate_with_retry(
    client: genai.Client,
    raw_text: str,
    candidates: list[dict],
):
    """Вызвать Gemini для проверки дубликата с повтором на 503/429.

    Retry-политика и обработка постоянных ошибок — те же, что у парсера ДЗ:
    постоянные ошибки (400/401/403) сразу дают LLMUnavailableError, временные
    повторяются до MAX_TRANSIENT_ATTEMPTS.
    """
    try:
        return client.models.generate_content(
            model=DEFAULT_MODEL,
            contents=raw_text,
            config=types.GenerateContentConfig(
                system_instruction=_build_duplicate_prompt(raw_text, candidates),
                response_mime_type="application/json",
                response_schema=DuplicateCheckResult,
            ),
        )
    except genai_errors.APIError as exc:
        if _is_transient_gemini_error(exc):
            raise
        raise LLMUnavailableError(
            f"Gemini API error {exc.code} {exc.status}: {exc.message}"
        ) from exc


def check_duplicate(
    raw_text: str,
    candidates: list[dict],
    client: genai.Client | None = None,
) -> int | None:
    """Вернуть id существующего задания, если новое сообщение — его дубликат.

    candidates — список {"id": int, "raw_text": str, "description": str}.
    Пустой список кандидатов — сразу None, без вызова LLM.
    """
    if not candidates:
        return None

    if client is None:
        client = get_llm_client()

    try:
        response = _check_duplicate_with_retry(client, raw_text, candidates)
    except genai_errors.APIError as exc:
        # Здесь остаются только временные ошибки, исчерпавшие все попытки.
        raise LLMUnavailableError(
            f"Gemini API error {exc.code} {exc.status}: {exc.message}"
        ) from exc

    raw_response = response.text or ""
    if not raw_response:
        raise LLMParsingError(raw_response, "LLM returned an empty response")

    try:
        result = DuplicateCheckResult.model_validate_json(raw_response)
    except ValidationError as exc:
        raise LLMParsingError(
            raw_response, f"LLM response failed validation: {exc}"
        ) from exc

    # Защита от галлюцинации: id, которого нет среди кандидатов, не принимаем.
    known_ids = {candidate["id"] for candidate in candidates}
    if result.duplicate_of_id not in known_ids:
        return None
    return result.duplicate_of_id
