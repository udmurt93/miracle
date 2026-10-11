import json
from datetime import date

import pytest
import tenacity
from google.genai import errors as genai_errors

from backend.app.llm import parser
from backend.app.llm.parser import (
    DEFAULT_CLARIFICATION_QUESTION,
    LLMParsingError,
    LLMUnavailableError,
    check_duplicate,
    parse_homework_text,
)
from backend.app.llm.schemas import DuplicateCheckResult, ParsedHomework

TODAY = date(2026, 9, 25)


@pytest.fixture(autouse=True)
def _no_retry_wait(monkeypatch) -> None:
    """Убрать реальные паузы tenacity в тестах (1s/2s), логику повторов не трогаем."""
    monkeypatch.setattr(
        parser._generate_with_retry.retry, "wait", tenacity.wait_none()
    )


def _server_error_503() -> genai_errors.ServerError:
    """503 UNAVAILABLE — временная ошибка (google-genai отдаёт ServerError)."""
    return genai_errors.ServerError(
        503,
        {"error": {"code": 503, "status": "UNAVAILABLE", "message": "overloaded"}},
    )


def _client_error_429() -> genai_errors.ClientError:
    """429 RESOURCE_EXHAUSTED — временная ошибка (google-genai отдаёт ClientError)."""
    return genai_errors.ClientError(
        429,
        {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}},
    )


def _client_error_400() -> genai_errors.ClientError:
    """400 INVALID_ARGUMENT — постоянная ошибка, повторять нельзя."""
    return genai_errors.ClientError(
        400,
        {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "bad request"}},
    )


class _FakeResponse:
    def __init__(self, text: str | None) -> None:
        self.text = text


class _FakeModels:
    def __init__(self, text: str | None) -> None:
        self._text = text
        self.calls: list[dict] = []

    def generate_content(self, **kwargs) -> _FakeResponse:
        self.calls.append(kwargs)
        return _FakeResponse(self._text)


class _FakeClient:
    def __init__(self, text: str | None) -> None:
        self.models = _FakeModels(text)


class _ScriptedModels:
    """Модель с заранее заданным сценарием: исключение или текст на каждый вызов."""

    def __init__(self, script: list) -> None:
        self._script = script
        self.calls: list[dict] = []

    def generate_content(self, **kwargs) -> _FakeResponse:
        self.calls.append(kwargs)
        item = self._script[len(self.calls) - 1]
        if isinstance(item, BaseException):
            raise item
        return _FakeResponse(item)


class _ScriptedClient:
    def __init__(self, script: list) -> None:
        self.models = _ScriptedModels(script)


def test_parses_valid_response() -> None:
    payload = json.dumps(
        {
            "subject": "Английский язык",
            "description": "Стр. 5, №6",
            "deadline": "2026-10-02",
            "needs_clarification": False,
            "clarification_question": None,
        }
    )
    client = _FakeClient(payload)

    result = parse_homework_text(
        "англ стр 5 номер 6",
        known_subjects=["Английский язык", "Математика"],
        today=TODAY,
        client=client,
    )

    assert isinstance(result, ParsedHomework)
    assert result.subject == "Английский язык"
    assert result.description == "Стр. 5, №6"
    assert result.deadline == date(2026, 10, 2)
    assert result.needs_clarification is False
    assert result.clarification_question is None


def test_request_uses_structured_output_and_context() -> None:
    client = _FakeClient(
        json.dumps(
            {
                "subject": "Математика",
                "description": "№124–126",
                "deadline": None,
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
    )

    parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    call = client.models.calls[0]
    assert call["contents"] == "математика 124-126"
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is ParsedHomework
    assert "Математика" in config.system_instruction
    assert TODAY.isoformat() in config.system_instruction


def test_parse_with_clarifications_puts_them_in_prompt() -> None:
    """Повторный разбор с уточнениями: исходное сообщение и уточнения — в промпте."""
    client = _FakeClient(
        json.dumps(
            {
                "subject": "Математика",
                "description": "Стр. 5",
                "deadline": "2026-10-02",
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
    )

    result = parse_homework_text(
        "стр 5",
        known_subjects=[],
        today=TODAY,
        clarifications=["это математика", "до пятницы"],
        client=client,
    )

    assert result.subject == "Математика"

    prompt = client.models.calls[0]["config"].system_instruction
    assert "Исходное сообщение: 'стр 5'" in prompt
    assert "Уточнения пользователя: 1. это математика; 2. до пятницы" in prompt
    # Правило «учитывать вместе» и допустимость неполного уточнения.
    assert "ВМЕСТЕ" in prompt
    assert "только предмет или только дата" in prompt
    assert "subject=null" in prompt


def test_parse_without_clarifications_keeps_prompt_unchanged() -> None:
    """None и пустой список уточнений — обычный разбор, без блока уточнений."""
    payload = json.dumps(
        {
            "subject": "Математика",
            "description": "Стр. 5",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )

    without_arg = _FakeClient(payload)
    parse_homework_text(
        "математика стр 5", known_subjects=[], today=TODAY, client=without_arg
    )

    empty_list = _FakeClient(payload)
    parse_homework_text(
        "математика стр 5",
        known_subjects=[],
        today=TODAY,
        clarifications=[],
        client=empty_list,
    )

    for client in (without_arg, empty_list):
        prompt = client.models.calls[0]["config"].system_instruction
        assert "Исходное сообщение" not in prompt
        assert "Уточнения пользователя" not in prompt
        assert "Это повторный разбор" not in prompt


def test_parse_with_clarifications_after_the_general_rules() -> None:
    """Блок уточнений дописывается в конец промпта, не ломая основные правила."""
    client = _FakeClient(
        json.dumps(
            {
                "subject": None,
                "description": "Стр. 5",
                "deadline": None,
                "needs_clarification": True,
                "clarification_question": "Какой предмет?",
            }
        )
    )

    result = parse_homework_text(
        "стр 5",
        known_subjects=[],
        today=TODAY,
        clarifications=["не знаю"],
        client=client,
    )

    prompt = client.models.calls[0]["config"].system_instruction
    assert prompt.index("НЕ сужай") < prompt.index("Это повторный разбор")
    # Контракт «нет предмета → нужно уточнение» продолжает работать.
    assert result.needs_clarification is True
    assert result.clarification_question == "Какой предмет?"


def test_parse_accepts_client_as_keyword_argument() -> None:
    """`client` остаётся инъектируемым по имени после добавления clarifications."""
    client = _FakeClient(
        json.dumps(
            {
                "subject": "Математика",
                "description": "Стр. 5",
                "deadline": None,
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
    )

    result = parse_homework_text(
        "математика стр 5", known_subjects=[], today=TODAY, client=client
    )

    assert result.subject == "Математика"


def test_system_prompt_keeps_general_subject_rules_and_examples() -> None:
    """Промпт не должен молча потерять правила обобщения предмета.

    Проверяем ключевые подстроки: правку промпта нельзя откатить незаметно.
    """
    client = _FakeClient(
        json.dumps(
            {
                "subject": "Математика",
                "description": "Стр. 5",
                "deadline": None,
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
    )

    parse_homework_text(
        "математика стр 5",
        known_subjects=["Математический анализ"],
        today=TODAY,
        client=client,
    )

    prompt = client.models.calls[0]["config"].system_instruction

    # known_subjects — подсказка про написание, а не готовый ответ.
    assert "Математический анализ" in prompt
    assert "ОБЩЕЙ форме" in prompt
    assert "НЕ сужай" in prompt
    assert "ТОЙ ЖЕ общности" in prompt
    assert "более узкое название, верни общее" in prompt
    # Явный контрпример: узкое название из списка не должно побеждать.
    assert "не превращает 'матан'" in prompt
    # Список предметов — не закрытый перечень: новый предмет возвращаем как есть.
    assert "Список предметов группы НЕ закрытый" in prompt
    assert "верни его в разумной короткой форме" in prompt

    # Примеры «вход → subject» на месте.
    assert "subject='Математика'" in prompt
    assert "subject='Русский язык'" in prompt
    assert "subject='Физкультура'" in prompt

    # Прежние правила про уточнение и дедлайн не потерялись.
    assert "subject=null" in prompt
    assert "needs_clarification=true" in prompt
    assert "deadline=null" in prompt
    assert "НЕ повод для needs_clarification" in prompt
    assert TODAY.isoformat() in prompt


def test_needs_clarification_when_subject_unclear() -> None:
    payload = json.dumps(
        {
            "subject": None,
            "description": "Решить номера 45-48",
            "deadline": None,
            "needs_clarification": True,
            "clarification_question": "По какому предмету задание?",
        }
    )

    result = parse_homework_text(
        "решить номера 45-48",
        known_subjects=[],
        today=TODAY,
        client=_FakeClient(payload),
    )

    assert result.subject is None
    assert result.needs_clarification is True
    assert result.clarification_question == "По какому предмету задание?"


def test_invalid_json_raises_llm_parsing_error() -> None:
    raw = "{this is not valid json"

    with pytest.raises(LLMParsingError) as exc_info:
        parse_homework_text(
            "англ стр 5",
            known_subjects=["Английский язык"],
            today=TODAY,
            client=_FakeClient(raw),
        )

    assert exc_info.value.raw_response == raw
    assert raw in str(exc_info.value)


def test_valid_json_wrong_shape_raises_llm_parsing_error() -> None:
    raw = json.dumps({"subject": "Математика"})

    with pytest.raises(LLMParsingError) as exc_info:
        parse_homework_text(
            "математика 124-126",
            known_subjects=["Математика"],
            today=TODAY,
            client=_FakeClient(raw),
        )

    assert exc_info.value.raw_response == raw


def test_empty_response_raises_llm_parsing_error() -> None:
    with pytest.raises(LLMParsingError):
        parse_homework_text(
            "англ стр 5",
            known_subjects=["Английский язык"],
            today=TODAY,
            client=_FakeClient(None),
        )


def test_uses_get_llm_client_when_client_not_injected(monkeypatch) -> None:
    fake = _FakeClient(
        json.dumps(
            {
                "subject": "Информатика",
                "description": "Доделать лабу 2",
                "deadline": None,
                "needs_clarification": False,
                "clarification_question": None,
            }
        )
    )
    monkeypatch.setattr(parser, "get_llm_client", lambda: fake)

    result = parse_homework_text(
        "по инфе доделать лабу 2",
        known_subjects=["Информатика"],
        today=TODAY,
    )

    assert result.subject == "Информатика"
    assert fake.models.calls


def test_forces_clarification_when_subject_missing_but_flag_false() -> None:
    """Намеренно нарушенный контракт: subject=null, needs_clarification=false."""
    payload = json.dumps(
        {
            "subject": None,
            "description": "Решить номера 45-48",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )

    result = parse_homework_text(
        "решить номера 45-48",
        known_subjects=[],
        today=TODAY,
        client=_FakeClient(payload),
    )

    assert result.subject is None
    assert result.needs_clarification is True
    assert result.clarification_question == DEFAULT_CLARIFICATION_QUESTION


def test_keeps_model_question_when_forcing_clarification() -> None:
    payload = json.dumps(
        {
            "subject": None,
            "description": "Решить номера 45-48",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": "Это математика или физика?",
        }
    )

    result = parse_homework_text(
        "решить номера 45-48",
        known_subjects=[],
        today=TODAY,
        client=_FakeClient(payload),
    )

    assert result.needs_clarification is True
    assert result.clarification_question == "Это математика или физика?"


def test_does_not_touch_valid_result_with_subject() -> None:
    """Если предмет есть, а флаг false — ничего не меняем."""
    payload = json.dumps(
        {
            "subject": "Математика",
            "description": "№124–126",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )

    result = parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=_FakeClient(payload),
    )

    assert result.needs_clarification is False
    assert result.clarification_question is None


def test_retries_transient_503_then_succeeds() -> None:
    """Первые 2 попытки — 503, третья успешная: результат, а не исключение."""
    payload = json.dumps(
        {
            "subject": "Английский язык",
            "description": "Стр. 5, №6",
            "deadline": "2026-10-02",
            "needs_clarification": False,
            "clarification_question": None,
        }
    )
    client = _ScriptedClient([_server_error_503(), _server_error_503(), payload])

    result = parse_homework_text(
        "англ стр 5 номер 6",
        known_subjects=["Английский язык", "Математика"],
        today=TODAY,
        client=client,
    )

    assert isinstance(result, ParsedHomework)
    assert result.subject == "Английский язык"
    assert result.description == "Стр. 5, №6"
    assert result.deadline == date(2026, 10, 2)
    assert len(client.models.calls) == 3


def test_retries_transient_429_then_succeeds() -> None:
    """429 RESOURCE_EXHAUSTED тоже повторяется (в google-genai это ClientError)."""
    payload = json.dumps(
        {
            "subject": "Математика",
            "description": "№124–126",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )
    client = _ScriptedClient([_client_error_429(), payload])

    result = parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert result.subject == "Математика"
    assert len(client.models.calls) == 2


def test_all_attempts_503_raise_llm_unavailable_error() -> None:
    """Если все попытки падают с 503 — поднимается LLMUnavailableError."""
    client = _ScriptedClient([_server_error_503()] * 3)

    with pytest.raises(LLMUnavailableError):
        parse_homework_text(
            "англ стр 5",
            known_subjects=["Английский язык"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 3


def test_persistent_400_is_not_retried_and_raises_unavailable() -> None:
    """400 — постоянная ошибка: одна попытка, без повторов."""
    client = _ScriptedClient([_client_error_400()])

    with pytest.raises(LLMUnavailableError):
        parse_homework_text(
            "англ стр 5",
            known_subjects=["Английский язык"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 1


def test_check_duplicate_empty_candidates_returns_none_without_llm() -> None:
    """Пустой список кандидатов — None, и LLM вообще не вызывается."""

    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for empty candidates")

    result = check_duplicate(
        "математика 124-126",
        candidates=[],
        client=_ExplodingClient(),
    )

    assert result is None


def test_check_duplicate_returns_valid_id_from_candidates() -> None:
    payload = json.dumps({"duplicate_of_id": 2})
    client = _FakeClient(payload)
    candidates = [
        {"id": 1, "raw_text": "математика стр 5", "description": "Стр. 5"},
        {"id": 2, "raw_text": "математика 124-126", "description": "№124–126"},
    ]

    result = check_duplicate("математика 124 126", candidates, client=client)

    assert result == 2
    call = client.models.calls[0]
    assert call["contents"] == "математика 124 126"
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is DuplicateCheckResult
    assert "id=2" in config.system_instruction
    assert "математика 124 126" in config.system_instruction


def test_check_duplicate_returns_none_for_unknown_id() -> None:
    """Модель вернула id, которого нет среди кандидатов — защита от галлюцинации."""
    client = _FakeClient(json.dumps({"duplicate_of_id": 999}))
    candidates = [
        {"id": 1, "raw_text": "математика стр 5", "description": "Стр. 5"},
    ]

    result = check_duplicate("математика стр 5", candidates, client=client)

    assert result is None


def test_check_duplicate_returns_none_when_model_says_no_duplicate() -> None:
    client = _FakeClient(json.dumps({"duplicate_of_id": None}))
    candidates = [
        {"id": 1, "raw_text": "математика стр 5", "description": "Стр. 5"},
    ]

    result = check_duplicate("физика стр 10", candidates, client=client)

    assert result is None


def test_check_duplicate_retries_transient_503() -> None:
    payload = json.dumps({"duplicate_of_id": 1})
    client = _ScriptedClient([_server_error_503(), payload])
    candidates = [
        {"id": 1, "raw_text": "математика стр 5", "description": "Стр. 5"},
    ]

    result = check_duplicate("математика стр 5", candidates, client=client)

    assert result == 1
    assert len(client.models.calls) == 2
