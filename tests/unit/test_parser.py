import base64
import io
import json
import zipfile
from datetime import date

import httpx
import pytest
import tenacity
from google.genai import errors as genai_errors

from backend.app.config import Settings, get_settings
from backend.app.llm import parser
from backend.app.llm.parser import (
    DEFAULT_CLARIFICATION_QUESTION,
    DEFAULT_MODEL,
    LLMParsingError,
    LLMUnavailableError,
    check_duplicate,
    extract_text_from_table,
    match_homework_subjects,
    parse_homework_edit,
    parse_homework_text,
    parse_schedule_image,
    parse_schedule_sources,
    parse_schedule_text,
    rerank_homework_search,
)
from backend.app.llm.schemas import (
    DuplicateCheckResult,
    HomeworkEditPatch,
    HomeworkSearchRanking,
    ParsedHomework,
    ParsedSchedule,
    ParsedScheduleSlot,
    SubjectMatchResult,
)

TODAY = date(2026, 9, 25)


@pytest.fixture(autouse=True)
def _no_retry_wait(monkeypatch) -> None:
    """Убрать реальные паузы tenacity в тестах (1s/2s), логику повторов не трогаем."""
    monkeypatch.setattr(
        parser._generate_with_retry.retry, "wait", tenacity.wait_none()
    )


@pytest.fixture(autouse=True)
def _clean_settings_cache():
    """Не дать настройкам с подменённым env протечь в следующие тесты."""
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_fallback_model(monkeypatch) -> None:
    """По умолчанию резервной модели нет: поведение одного вызова под тестом.

    Тесты резерва сами подменяют `_fallback_model`.
    """
    monkeypatch.setattr(parser, "_fallback_model", lambda primary: None)


@pytest.fixture(autouse=True)
def _no_fallback_provider(monkeypatch) -> None:
    """По умолчанию OpenAI-совместимый резерв не настроен (иначе сеть в тестах).

    Тесты резерва сами выставляют `FALLBACK_LLM_*` через monkeypatch.

    Именно ПУСТАЯ переменная, а не `delenv`: pydantic-settings читает ещё и
    локальный `.env`, и удаление ключа из окружения вернуло бы значение из
    файла — тогда обычный тест ушёл бы в реальный NVIDIA NIM.
    """
    for name in (
        "FALLBACK_LLM_BASE_URL",
        "FALLBACK_LLM_API_KEY",
        "FALLBACK_LLM_MODEL",
    ):
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()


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


EDIT_CURRENT = {
    "subject": "Математика",
    "description": "Стр. 10, №5",
    "deadline": date(2026, 10, 1),
    "deadline_from_schedule": False,
}


def test_parse_homework_edit_returns_only_returned_fields() -> None:
    client = _FakeClient(json.dumps({"subject": "Физика"}))

    patch = parse_homework_edit(
        "замени предмет на физику",
        EDIT_CURRENT,
        today=TODAY,
        client=client,
    )

    assert isinstance(patch, HomeworkEditPatch)
    assert patch.subject == "Физика"
    assert patch.description is None
    assert patch.deadline is None
    assert patch.deadline_from_schedule is None
    assert patch.model_fields_set == {"subject"}


def test_parse_homework_edit_request_uses_current_state_and_subjects() -> None:
    client = _FakeClient(json.dumps({}))

    parse_homework_edit(
        "перенеси срок на 20 декабря",
        EDIT_CURRENT,
        today=TODAY,
        known_subjects=["Математика", "Физика"],
        client=client,
    )

    call = client.models.calls[0]
    assert call["contents"] == "перенеси срок на 20 декабря"
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is HomeworkEditPatch
    prompt = config.system_instruction
    assert "Математика" in prompt
    assert "Физика" in prompt
    assert "Стр. 10, №5" in prompt
    assert "2026-10-01" in prompt
    assert TODAY.isoformat() in prompt
    assert "ТОЛЬКО" in prompt


def test_parse_homework_edit_keeps_explicit_null_deadline() -> None:
    """Явный null отличается от «поля не было» через model_fields_set."""
    client = _FakeClient(json.dumps({"deadline": None}))

    patch = parse_homework_edit(
        "сними срок", EDIT_CURRENT, today=TODAY, client=client
    )

    assert patch.deadline is None
    assert "deadline" in patch.model_fields_set


def test_parse_homework_edit_uses_known_schedule_deadline_words() -> None:
    client = _FakeClient(json.dumps({}))

    parse_homework_edit(
        "поменяй описание",
        {
            "subject": None,
            "description": None,
            "deadline": None,
            "deadline_from_schedule": True,
        },
        today=TODAY,
        client=client,
    )

    prompt = client.models.calls[0]["config"].system_instruction
    # Дата «по расписанию» не выдумывается, а описывается словами.
    assert "по расписанию" in prompt
    assert "(срока нет)" not in prompt


def test_parse_homework_edit_clarification_drops_partial_patch() -> None:
    client = _FakeClient(
        json.dumps(
            {
                "subject": "Физика",
                "needs_clarification": True,
                "clarification_question": None,
            }
        )
    )

    patch = parse_homework_edit(
        "поменяй как-нибудь", EDIT_CURRENT, today=TODAY, client=client
    )

    assert patch.needs_clarification is True
    assert patch.clarification_question
    assert patch.subject is None
    assert patch.model_fields_set == {
        "needs_clarification",
        "clarification_question",
    }


def test_parse_homework_edit_passes_clarifications_to_prompt() -> None:
    client = _FakeClient(json.dumps({}))

    parse_homework_edit(
        "перенеси срок",
        EDIT_CURRENT,
        clarifications=["на следующую пятницу"],
        today=TODAY,
        client=client,
    )

    prompt = client.models.calls[0]["config"].system_instruction
    assert "на следующую пятницу" in prompt


def test_parse_homework_edit_invalid_json_raises_parsing_error() -> None:
    client = _FakeClient("not a json")

    with pytest.raises(LLMParsingError):
        parse_homework_edit("правка", EDIT_CURRENT, today=TODAY, client=client)


def _homework_json() -> str:
    return json.dumps(
        {
            "subject": "Математика",
            "description": "№124–126",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )


def test_uses_default_gemini_model_from_settings(monkeypatch) -> None:
    """Без GEMINI_MODEL и без явного model уходит дефолт gemini-3.5-flash-lite."""
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    get_settings.cache_clear()
    client = _FakeClient(_homework_json())

    parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert client.models.calls[0]["model"] == "gemini-3.5-flash-lite"
    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"


def test_gemini_model_env_override_reaches_client(monkeypatch) -> None:
    """`GEMINI_MODEL` из окружения реально уходит в вызов клиента."""
    monkeypatch.setenv("GEMINI_MODEL", "gemini-env-override")
    get_settings.cache_clear()
    client = _FakeClient(_homework_json())

    parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert client.models.calls[0]["model"] == "gemini-env-override"


def test_explicit_model_argument_wins_over_settings(monkeypatch) -> None:
    """Явный `model` важнее настройки: дефолт не перебивает аргумент."""
    monkeypatch.setenv("GEMINI_MODEL", "gemini-env-override")
    get_settings.cache_clear()
    client = _FakeClient(_homework_json())

    parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
        model="gemini-explicit",
    )

    assert client.models.calls[0]["model"] == "gemini-explicit"


def test_default_model_constant_matches_settings_default() -> None:
    """Константа и дефолт Settings не расходятся (иначе .env.example врёт)."""
    assert Settings.model_fields["gemini_model"].default == DEFAULT_MODEL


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


# --- Шаг 14.1: сетевые обрывы и разбор расписания -------------------------


def _remote_protocol_error() -> httpx.RemoteProtocolError:
    """Обрыв соединения — то, что живой чек 13.2 поймал на реальном Gemini."""
    return httpx.RemoteProtocolError(
        "Server disconnected without sending a response"
    )


def test_retries_transport_error_then_succeeds() -> None:
    """2 сетевых обрыва (RemoteProtocolError, ConnectError) → успех на 3-й."""
    payload = json.dumps(
        {
            "subject": "Математика",
            "description": "№124–126",
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
        }
    )
    client = _ScriptedClient(
        [_remote_protocol_error(), httpx.ConnectError("connection refused"), payload]
    )

    result = parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert result.subject == "Математика"
    assert len(client.models.calls) == 3


def test_all_attempts_transport_error_raise_llm_unavailable_error() -> None:
    """3 сетевых обрыва подряд → LLMUnavailableError, а не голый httpx-эксепшен."""
    client = _ScriptedClient([_remote_protocol_error()] * 3)

    with pytest.raises(LLMUnavailableError) as exc_info:
        parse_homework_text(
            "математика 124-126",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 3
    assert "RemoteProtocolError" in str(exc_info.value)


def test_check_duplicate_wraps_transport_error_after_retries() -> None:
    candidates = [
        {"id": 1, "raw_text": "математика стр 5", "description": "Стр. 5"},
    ]
    client = _ScriptedClient([httpx.ReadTimeout("timed out")] * 3)

    with pytest.raises(LLMUnavailableError):
        check_duplicate("математика стр 5", candidates, client=client)

    assert len(client.models.calls) == 3


def test_schedule_text_returns_normalized_slots() -> None:
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "  математика  ", "week_type": "every"},
                {"weekday": 2, "subject": "Русский язык", "week_type": "even"},
            ]
        }
    )
    client = _FakeClient(payload)

    result = parse_schedule_text(
        "Понедельник: математика. Среда: русский язык (чёт).",
        known_subjects=["Математика"],
        schedule_mode="biweekly",
        client=client,
    )

    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (0, "Математика", "every"),
        (2, "Русский язык", "even"),
    ]
    call = client.models.calls[0]
    assert call["contents"].startswith("Понедельник")
    assert call["config"].response_schema is ParsedSchedule
    assert "Математика" in call["config"].system_instruction


def test_schedule_text_empty_input_does_not_call_llm() -> None:
    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for blank schedule text")

    for raw_text in ("", "   \n\t "):
        result = parse_schedule_text(raw_text, client=_ExplodingClient())
        assert result.slots == []


def test_schedule_text_weekly_mode_forces_every_week_type() -> None:
    """Гарантия кодом: в режиме одной недели odd/even от модели не проходят."""
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "Физика", "week_type": "odd"},
                {"weekday": 0, "subject": "Химия", "week_type": "even"},
            ]
        }
    )

    result = parse_schedule_text(
        "Понедельник: физика (нечёт), химия (чёт)",
        schedule_mode="weekly",
        client=_FakeClient(payload),
    )

    assert [slot.week_type for slot in result.slots] == ["every", "every"]


def test_schedule_text_biweekly_mode_keeps_week_type() -> None:
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 1, "subject": "Физика", "week_type": "odd"},
                {"weekday": 1, "subject": "Физкультура", "week_type": "even"},
            ]
        }
    )

    result = parse_schedule_text(
        "Вторник: физика (числитель), физкультура (знаменатель)",
        schedule_mode="biweekly",
        client=_FakeClient(payload),
    )

    assert [slot.week_type for slot in result.slots] == ["odd", "even"]


def test_schedule_prompt_mentions_mode_and_week_type_markers() -> None:
    payload = json.dumps({"slots": []})

    weekly_client = _FakeClient(payload)
    parse_schedule_text("расписание", schedule_mode="weekly", client=weekly_client)
    weekly_prompt = weekly_client.models.calls[0]["config"].system_instruction
    assert "ОДНОЙ неделе" in weekly_prompt
    assert "week_type='every'" in weekly_prompt
    assert "slots=[]" in weekly_prompt

    biweekly_client = _FakeClient(payload)
    parse_schedule_text(
        "расписание", schedule_mode="biweekly", client=biweekly_client
    )
    biweekly_prompt = biweekly_client.models.calls[0]["config"].system_instruction
    assert "ДВУМ неделям" in biweekly_prompt
    assert "числитель" in biweekly_prompt
    assert "знаменатель" in biweekly_prompt


def test_schedule_text_fixed_weekday_forces_prompt_and_slots() -> None:
    """Шаг 19: день задан ботом — промпт называет день, а слоты получают его."""
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 5, "subject": " математика ", "week_type": "every"},
                {"weekday": 3, "subject": "физика", "week_type": "even"},
            ]
        }
    )
    client = _FakeClient(payload)

    result = parse_schedule_text(
        "Математика, физика (чёт)",
        schedule_mode="biweekly",
        client=client,
        fixed_weekday=0,
    )

    prompt = client.models.calls[0]["config"].system_instruction
    assert "Понедельник" in prompt
    assert "строго на конкретный день" in prompt
    # День из ответа модели (5 и 3) игнорируется: код выставляет понедельник.
    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (0, "Математика", "every"),
        (0, "Физика", "even"),
    ]


def test_schedule_normalize_fixed_weekday_keeps_lessons_and_weekly_rule() -> None:
    """Шаг 22.1: без номера/времени пары НЕ схлопываются, даже с одним днём.

    Раньше нормализация считала (weekday, subject, week_type) дубликатом и
    теряла вторую пару. Теперь две пары одного предмета в день — две пары:
    у них нет данных, по которым их можно считать одним и тем же слотом.
    """
    parsed = ParsedSchedule(
        slots=[
            ParsedScheduleSlot(weekday=2, subject="Математика", week_type="odd"),
            ParsedScheduleSlot(weekday=4, subject="математика", week_type="odd"),
        ]
    )

    result = parser._normalize_parsed_schedule(parsed, "weekly", fixed_weekday=2)

    # День принудительно = 2, weekly превращает odd в every, обе пары живы.
    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (2, "Математика", "every"),
        (2, "Математика", "every"),
    ]


def test_schedule_keeps_two_lessons_of_one_subject_with_numbers() -> None:
    """Две пары одного предмета с номерами 1 и 2 — два отдельных слота."""
    payload = json.dumps(
        {
            "slots": [
                {
                    "weekday": 0,
                    "subject": "Математика",
                    "lesson_number": 1,
                    "lesson_time": "08:00–09:30",
                },
                {
                    "weekday": 0,
                    "subject": "Математика",
                    "lesson_number": 2,
                    "lesson_time": "09:45–11:15",
                },
            ]
        }
    )

    result = parse_schedule_text("пн: 1) математика 8:00, 2) математика 9:45", client=_FakeClient(payload))

    assert [(s.subject, s.lesson_number, s.lesson_time) for s in result.slots] == [
        ("Математика", 1, "08:00–09:30"),
        ("Математика", 2, "09:45–11:15"),
    ]


def test_schedule_keeps_bare_duplicate_lessons_without_numbers() -> None:
    """«Математика, Математика» без номеров — две пары, а не одна."""
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "Математика"},
                {"weekday": 0, "subject": "  математика "},
            ]
        }
    )

    result = parse_schedule_text("понедельник математика, математика", client=_FakeClient(payload))

    assert [(s.weekday, s.subject) for s in result.slots] == [
        (0, "Математика"),
        (0, "Математика"),
    ]


def test_schedule_collapses_exact_duplicate_lesson_and_fills_details() -> None:
    """Точная накладка (перекрывающиеся скриншоты) — один слот с деталями."""
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 1, "subject": "Физика", "lesson_number": 2},
                {
                    "weekday": 1,
                    "subject": "физика",
                    "lesson_number": 2,
                    "room": "305",
                    "teacher": "Петров П. П.",
                },
            ]
        }
    )

    result = parse_schedule_text("вторник физика 2 пара", client=_FakeClient(payload))

    assert len(result.slots) == 1
    slot = result.slots[0]
    assert (slot.subject, slot.lesson_number) == ("Физика", 2)
    # Пустые поля первого вхождения добираются из второго.
    assert slot.room == "305"
    assert slot.teacher == "Петров П. П."


def test_schedule_normalizes_lesson_details_and_drops_empty_strings() -> None:
    payload = json.dumps(
        {
            "slots": [
                {
                    "weekday": 2,
                    "subject": "Химия",
                    "lesson_number": 3,
                    "lesson_time": " 08:00 - 09:30 ",
                    "room": "  ",
                    "teacher": "  Иванов И. И. ",
                },
                {
                    "weekday": 2,
                    "subject": "Физика",
                    "lesson_number": 99,
                    "lesson_time": "",
                    "room": "ауд. 12",
                    "teacher": "",
                },
            ]
        }
    )

    result = parse_schedule_text("среда химия, физика", client=_FakeClient(payload))

    chemistry, physics = result.slots
    # Тире нормализовано, пробелы убраны, пустая строка — None.
    assert chemistry.lesson_time == "08:00–09:30"
    assert chemistry.room is None
    assert chemistry.teacher == "Иванов И. И."
    # Номер вне 1..20 — считаем, что данных нет.
    assert physics.lesson_number is None
    assert physics.lesson_time is None
    assert physics.room == "ауд. 12"
    assert physics.teacher is None


def test_schedule_drops_blank_subjects_and_keeps_week_types() -> None:
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "Математика", "week_type": "every"},
                {"weekday": 0, "subject": "   ", "week_type": "every"},
                {"weekday": 0, "subject": "", "week_type": "every"},
                {"weekday": 3, "subject": "История", "week_type": "every"},
                {"weekday": 3, "subject": "История", "week_type": "odd"},
            ]
        }
    )

    result = parse_schedule_text(
        "понедельник математика, четверг история",
        schedule_mode="biweekly",
        client=_FakeClient(payload),
    )

    # Пустые предметы отброшены, разные типы недели — разные слоты.
    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (0, "Математика", "every"),
        (3, "История", "every"),
        (3, "История", "odd"),
    ]


def test_schedule_normalization_drops_weekday_out_of_range() -> None:
    """День вне 0..6 отбрасывается, даже если объект собрали в обход валидации."""
    parsed = ParsedSchedule(
        slots=[
            ParsedScheduleSlot.model_construct(
                weekday=9, subject="Математика", week_type="every"
            ),
            ParsedScheduleSlot(weekday=1, subject="Физика", week_type="every"),
        ]
    )

    result = parser._normalize_parsed_schedule(parsed, "weekly")

    assert [(s.weekday, s.subject) for s in result.slots] == [(1, "Физика")]


def test_schedule_text_invalid_response_raises_parsing_error() -> None:
    """weekday вне 0..6 в ответе модели — LLMParsingError, а не тихая правка."""
    with pytest.raises(LLMParsingError):
        parse_schedule_text(
            "понедельник математика",
            client=_FakeClient(
                json.dumps({"slots": [{"weekday": 9, "subject": "X"}]})
            ),
        )


def test_schedule_text_retries_transport_error() -> None:
    payload = json.dumps({"slots": [{"weekday": 0, "subject": "Математика"}]})
    client = _ScriptedClient([_remote_protocol_error(), payload])

    result = parse_schedule_text("понедельник математика", client=client)

    assert len(result.slots) == 1
    assert len(client.models.calls) == 2


def _image_bytes(
    size: tuple[int, int] = (40, 30),
    mode: str = "RGB",
    color=(255, 255, 255),
    fmt: str = "JPEG",
) -> bytes:
    """Настоящая картинка через Pillow: gemini-слой ждёт валидный файл."""
    from PIL import Image

    buffer = io.BytesIO()
    if mode == "RGBA":
        color = (255, 0, 0, 0)
    Image.new(mode, size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def test_schedule_image_passes_bytes_and_mime_type() -> None:
    payload = json.dumps({"slots": [{"weekday": 4, "subject": "физика"}]})
    client = _FakeClient(payload)
    image_bytes = _image_bytes(fmt="JPEG")

    result = parse_schedule_image(
        image_bytes,
        "image/jpeg",
        known_subjects=["Физика"],
        client=client,
    )

    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (4, "Физика", "every")
    ]
    contents = client.models.calls[0]["contents"]
    assert isinstance(contents, list) and len(contents) == 2
    assert "расписани" in contents[0].lower()
    part = contents[1]
    # Мелкий JPEG не пережимается: байты уходят как есть.
    assert part.inline_data.data == image_bytes
    assert part.inline_data.mime_type == "image/jpeg"
    assert client.models.calls[0]["config"].response_schema is ParsedSchedule


def test_parse_schedule_sources_sends_all_parts_in_one_call() -> None:
    """Шаг 22.1: 2 фото + таблица — ОДИН запрос к LLM, все части внутри."""
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "Математика", "lesson_number": 1},
                {"weekday": 5, "subject": "Физика", "lesson_number": 2},
            ]
        }
    )
    client = _FakeClient(payload)
    first = _image_bytes(fmt="JPEG")
    second = _image_bytes(size=(60, 40), fmt="PNG")

    result = parse_schedule_sources(
        raw_text="Будни и суббота — одно расписание",
        extracted_tables=[("schedule.csv", "Понедельник | Математика")],
        images=[(first, "image/jpeg"), (second, "image/png")],
        known_subjects=["Математика"],
        client=client,
    )

    assert [(s.weekday, s.subject) for s in result.slots] == [
        (0, "Математика"),
        (5, "Физика"),
    ]
    # Ровно один вызов модели на все части.
    assert len(client.models.calls) == 1
    call = client.models.calls[0]
    contents = call["contents"]
    assert isinstance(contents, list)
    # Вступление + два изображения.
    assert len(contents) == 3
    assert "Будни и суббота" in contents[0]
    # Таблица уходит текстом с заголовком файла.
    assert "--- Файл: schedule.csv ---" in contents[0]
    assert "Понедельник | Математика" in contents[0]
    # Части одного расписания — промпт просит объединить их.
    assert "НЕСКОЛЬКИХ ЧАСТЕЙ" in call["config"].system_instruction
    assert call["config"].response_schema is ParsedSchedule
    assert contents[1].inline_data.mime_type == "image/jpeg"
    # PNG пережат в JPEG при подготовке — но здесь подготовка не делается:
    # router отдаёт уже готовые байты, а тест проверяет их передачу как есть.
    assert contents[2].inline_data.mime_type == "image/png"


def test_parse_schedule_sources_without_sources_skips_llm() -> None:
    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for empty sources")

    result = parse_schedule_sources(
        raw_text="   ",
        extracted_tables=[("empty.csv", "  ")],
        client=_ExplodingClient(),
    )

    assert result.slots == []


def test_parse_schedule_sources_rejects_broken_image_before_llm() -> None:
    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for invalid images")

    with pytest.raises(ValueError):
        parse_schedule_sources(images=[(b"", "image/jpeg")], client=_ExplodingClient())
    with pytest.raises(ValueError):
        parse_schedule_sources(
            images=[(b"data", "image/gif")], client=_ExplodingClient()
        )


# --- Шаг 17: подготовка фото для Gemini -----------------------------------


def test_large_phone_photo_is_shrunk_to_limit() -> None:
    """3000×2000 с телефона уменьшается до <= 1800 px по большей стороне."""
    from PIL import Image

    image_bytes = _image_bytes(size=(3000, 2000))

    prepared, mime = parser._prepare_image_for_llm(image_bytes, "image/jpeg")

    assert mime == "image/jpeg"
    with Image.open(io.BytesIO(prepared)) as image:
        assert max(image.size) <= parser.MAX_IMAGE_SIDE
        assert image.size == (1800, 1200)


def test_rgba_png_is_flattened_to_rgb_jpeg() -> None:
    """PNG с прозрачностью (скриншот) конвертируется в RGB на белом фоне."""
    from PIL import Image

    image_bytes = _image_bytes(size=(200, 100), mode="RGBA", fmt="PNG")

    prepared, mime = parser._prepare_image_for_llm(image_bytes, "image/png")

    assert mime == "image/jpeg"
    with Image.open(io.BytesIO(prepared)) as image:
        assert image.mode == "RGB"
        # Прозрачный пиксель стал белым, а не чёрным.
        assert image.getpixel((0, 0)) == (255, 255, 255)


def test_broken_image_is_rejected_before_llm_call() -> None:
    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for a broken image")

    with pytest.raises(ValueError):
        parse_schedule_image(b"not an image at all", "image/jpeg")
    with pytest.raises(ValueError):
        parse_schedule_image(
            b"\x89PNG\r\n\x1a\n truncated",
            "image/png",
            client=_ExplodingClient(),
        )


def test_schedule_image_rejects_bad_input_without_llm_call() -> None:
    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for invalid image input")

    with pytest.raises(ValueError):
        parse_schedule_image(b"data", "image/gif", client=_ExplodingClient())
    with pytest.raises(ValueError):
        parse_schedule_image(b"data", "application/pdf", client=_ExplodingClient())
    with pytest.raises(ValueError):
        parse_schedule_image(b"", "image/jpeg", client=_ExplodingClient())


# --- Шаг 14.1 / 17: чтение таблиц (CSV и XLSX) ---------------------------


def _xlsx_bytes(rows: list[list], sheet_title: str = "Расписание", merges=None,
                extra_sheet: tuple[str, list[list]] | None = None) -> bytes:
    """Собрать настоящий XLSX через openpyxl (как Excel сохраняет файл)."""
    import openpyxl

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_title
    for row in rows:
        worksheet.append(row)
    for cell_range in merges or []:
        worksheet.merge_cells(cell_range)
    if extra_sheet is not None:
        title, extra_rows = extra_sheet
        extra = workbook.create_sheet(title=title)
        for row in extra_rows:
            extra.append(row)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_extract_csv_utf8_with_bom_and_semicolon() -> None:
    """Excel-овский CSV: BOM, ';' как разделитель и пустая строка внутри."""
    content = "День;Предмет\nПонедельник;Математика\n\nСреда;Физика\n"
    table = extract_text_from_table(content.encode("utf-8-sig"), "schedule.csv")

    assert table == "День | Предмет\nПонедельник | Математика\nСреда | Физика"


def test_extract_csv_utf8_with_comma() -> None:
    content = "day,subject\nMonday,Math\n"
    assert extract_text_from_table(
        content.encode("utf-8"), "schedule.csv"
    ) == "day | subject\nMonday | Math"


def test_extract_csv_cp1251() -> None:
    content = "День;Предмет\nВторник;История\n"
    table = extract_text_from_table(content.encode("cp1251"), "schedule.CSV")

    assert table == "День | Предмет\nВторник | История"


def test_extract_csv_utf16_with_tabs() -> None:
    """«Юникод-текст» из Excel — UTF-16 с BOM и табами как разделителями."""
    content = "День\tПредмет\nПонедельник\tМатематика\n"
    table = extract_text_from_table(
        content.encode("utf-16"), "schedule.csv"
    )

    assert table == "День | Предмет\nПонедельник | Математика"


def test_extract_csv_unknown_encoding_does_not_crash() -> None:
    """Неизвестная кодировка не должна ронять импорт: битые байты заменяются."""
    # 0x98 не определён ни в utf-8, ни в cp1251 — раньше здесь был ValueError.
    table = extract_text_from_table(b"\x98 abc", "schedule.csv")

    assert "abc" in table
    assert "\ufffd" in table


def test_extract_csv_single_column_sniffer_failure_is_handled() -> None:
    """РЕГРЕССИЯ из `текст ошибок.txt`: csv.Sniffer бросает csv.Error.

    Одностолбцовый файл не имеет разделителя — Sniffer падал `csv.Error`,
    который не наследник ValueError, и запрос уходил в HTTP 500.
    """
    content = "Понедельник\nВторник\nСреда\n"
    table = extract_text_from_table(content.encode("utf-8"), "schedule.csv")

    assert table == "Понедельник\nВторник\nСреда"


def test_extract_csv_uneven_rows_and_quotes_do_not_raise() -> None:
    """РЕГРЕССИЯ: неравномерные строки и перенос внутри значения."""
    # Sniffer спотыкается о разные длины строк, а csv.reader — о перенос строки
    # внутри значения без кавычек. Раньше оба случая давали 500.
    content = (
        "День;Предмет;Аудитория\n"
        "Понедельник;Математика\n"
        "Вторник;Физика;201\n"
        "Среда;История;ауд. 5\n202"
    )
    table = extract_text_from_table(content.encode("cp1251"), "schedule.csv")

    lines = table.splitlines()
    assert lines[0] == "День | Предмет | Аудитория"
    assert "Понедельник | Математика" in lines
    assert "Вторник | Физика | 201" in lines


def test_extract_csv_empty_file_raises_value_error() -> None:
    with pytest.raises(ValueError):
        extract_text_from_table(b"", "schedule.csv")
    with pytest.raises(ValueError):
        extract_text_from_table(b"\n\n", "schedule.csv")


def test_extract_xlsx_expands_merged_cells_and_drops_empty_tail() -> None:
    """Главный баг реальных вузовских XLSX: объединённые дни недели.

    День объединён по вертикали на 4 пары, предмет — по горизонтали на 2
    подгруппы, снизу — 500 пустых отформатированных строк. День должен
    оказаться в каждой строке блока, пустые хвосты — отброшены.
    """
    rows: list[list] = [
        ["День", "Время", "Предмет", None],
        ["Понедельник", "09:00", "Математика", None],
        [None, "10:40", "Физика", None],
        [None, "12:20", "История", None],
        [None, "14:00", "Химия", None],
    ]
    # 500 пустых «отформатированных» строк в Excel всё равно не сохраняют
    # значения, но max_row остаётся большим — проверим это явно.
    empty_tail = [[None] * 4 for _ in range(500)]
    data = _xlsx_bytes(
        rows + empty_tail,
        merges=["A2:A5", "C1:D1"],
    )

    table = extract_text_from_table(data, "schedule.xlsx")
    lines = table.splitlines()

    assert lines[0] == "День | Время | Предмет"
    assert lines[1] == "Понедельник | 09:00 | Математика"
    # День недели раскрыт в каждую строку объединённого диапазона.
    assert lines[2] == "Понедельник | 10:40 | Физика"
    assert lines[3] == "Понедельник | 12:20 | История"
    assert lines[4] == "Понедельник | 14:00 | Химия"
    assert len(lines) == 5


def test_extract_xlsx_formats_dates_times_and_numbers() -> None:
    from datetime import datetime, time

    rows = [
        ["День", "Начало", "Дата", "Часов"],
        ["Вторник", time(10, 40), datetime(2026, 9, 25), 3.0],
    ]
    table = extract_text_from_table(_xlsx_bytes(rows), "schedule.xlsx")

    assert table.splitlines()[1] == "Вторник | 10:40 | 25.09.2026 | 3"


def test_extract_xlsx_multiple_sheets_are_labelled() -> None:
    data = _xlsx_bytes(
        [["Первая", "Пара"]],
        sheet_title="1 курс",
        extra_sheet=("2 курс", [["Вторая", "Пара"]]),
    )

    lines = extract_text_from_table(data, "schedule.xlsx").splitlines()

    assert lines == [
        "--- Лист: 1 курс ---",
        "Первая | Пара",
        "--- Лист: 2 курс ---",
        "Вторая | Пара",
    ]


def test_extract_xlsx_truncates_huge_table_text(monkeypatch, caplog) -> None:
    monkeypatch.setattr(parser, "MAX_TABLE_TEXT_LENGTH", 20)
    data = _xlsx_bytes([["очень длинная строка таблицы", "ещё одна"]])

    with caplog.at_level("WARNING", logger="miracle.llm"):
        table = extract_text_from_table(data, "schedule.xlsx")

    assert len(table) == 20
    assert "truncated" in caplog.text


def test_extract_table_rejects_broken_and_unsupported_files() -> None:
    with pytest.raises(ValueError):
        extract_text_from_table(b"not a zip", "schedule.xlsx")
    with pytest.raises(ValueError):
        extract_text_from_table(b"\x00\x01\x02\x03", "schedule.xlsx")
    with pytest.raises(ValueError):
        extract_text_from_table(b"", "schedule.csv")
    with pytest.raises(ValueError):
        extract_text_from_table(b"a,b", "schedule.pdf")


def test_extract_xls_gives_resave_hint() -> None:
    """Старый .xls — понятный ValueError с подсказкой, а не 500."""
    with pytest.raises(ValueError, match="\\.xls"):
        extract_text_from_table(b"a,b\n1,2", "schedule.xls")


# --- Шаг 17: причину сбоя LLM видно в логах -------------------------------


def test_fatal_api_error_is_logged_with_code_and_message(caplog) -> None:
    """РЕГРЕССИЯ из `текст ошибок.txt`: 503 для клиента скрывал 400 Gemini."""
    client = _ScriptedClient([_client_error_400()])

    with caplog.at_level("ERROR", logger="miracle.llm"):
        with pytest.raises(LLMUnavailableError):
            parse_homework_text(
                "англ стр 5",
                known_subjects=["Английский язык"],
                today=TODAY,
                client=client,
            )

    text = caplog.text
    assert "miracle.llm" in text
    assert "code=400" in text
    assert "INVALID_ARGUMENT" in text
    assert "bad request" in text
    # Модель тоже должна быть в логе: без неё непонятно, что чинить.
    assert parser.DEFAULT_MODEL in text


def test_each_failed_retry_is_logged_as_warning(caplog) -> None:
    client = _ScriptedClient([_server_error_503(), _server_error_503(), _homework_json()])

    with caplog.at_level("WARNING", logger="miracle.llm"):
        parse_homework_text(
            "математика 124-126",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "miracle.llm" and record.levelname == "WARNING"
    ]
    assert len(warnings) == 2
    assert "attempt 1/3" in warnings[0]
    assert "attempt 2/3" in warnings[1]
    assert "code=503" in warnings[0]
    assert "UNAVAILABLE" in warnings[0]
    assert "elapsed=" in warnings[0]


def test_exhausted_retries_are_logged_as_error(caplog) -> None:
    client = _ScriptedClient([_server_error_503()] * 3)

    with caplog.at_level("ERROR", logger="miracle.llm"):
        with pytest.raises(LLMUnavailableError):
            parse_homework_text(
                "математика",
                known_subjects=["Математика"],
                today=TODAY,
                client=client,
            )

    errors = [
        record.getMessage()
        for record in caplog.records
        if record.name == "miracle.llm" and record.levelname == "ERROR"
    ]
    assert any("Gemini unavailable" in message for message in errors)
    assert any("code=503" in message for message in errors)


def test_falls_back_to_second_model_after_exhausted_503(monkeypatch) -> None:
    """Резервная модель подхватывает, когда основная перегружена.

    Именно это случилось в живой проверке: gemini-3.5-flash-lite отвечал
    503 UNAVAILABLE, и весь импорт расписания падал в 503.
    """
    monkeypatch.setattr(
        parser, "_fallback_model", lambda primary: "gemini-3.5-flash"
    )
    client = _ScriptedClient(
        [_server_error_503(), _server_error_503(), _server_error_503(), _homework_json()]
    )

    result = parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert result.subject == "Математика"
    models = [call["model"] for call in client.models.calls]
    assert models == [DEFAULT_MODEL] * 3 + ["gemini-3.5-flash"]


def test_fatal_404_on_primary_model_uses_fallback(monkeypatch, caplog) -> None:
    """Выведенная из эксплуатации модель (404) не должна блокировать импорт."""
    monkeypatch.setattr(
        parser, "_fallback_model", lambda primary: "gemini-3.5-flash"
    )
    not_found = genai_errors.ClientError(
        404,
        {
            "error": {
                "code": 404,
                "status": "NOT_FOUND",
                "message": "models/gemini-2.5-flash is not found",
            }
        },
    )
    client = _ScriptedClient([not_found, _homework_json()])

    with caplog.at_level("ERROR", logger="miracle.llm"):
        result = parse_homework_text(
            "математика 124-126",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert result.subject == "Математика"
    assert len(client.models.calls) == 2
    assert "code=404" in caplog.text
    assert "NOT_FOUND" in caplog.text


def test_all_models_failing_still_raise_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        parser, "_fallback_model", lambda primary: "gemini-3.5-flash"
    )
    client = _ScriptedClient([_server_error_503()] * 6)

    with pytest.raises(LLMUnavailableError):
        parse_homework_text(
            "математика",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 6


def test_invalid_llm_response_is_logged_with_fragment(caplog) -> None:
    client = _FakeClient("not json at all")

    with caplog.at_level("ERROR", logger="miracle.llm"):
        with pytest.raises(LLMParsingError):
            parse_homework_text(
                "математика",
                known_subjects=["Математика"],
                today=TODAY,
                client=client,
            )

    assert "failed validation" in caplog.text
    assert "not json at all" in caplog.text


def test_empty_llm_response_is_logged(caplog) -> None:
    client = _FakeClient("")

    with caplog.at_level("ERROR", logger="miracle.llm"):
        with pytest.raises(LLMParsingError):
            parse_schedule_text("пн математика", client=client)

    assert "empty response" in caplog.text


# --- Шаг 18: приоритет расписания и перепривязка старых ДЗ ----------------


def test_parse_homework_puts_schedule_subjects_into_priority_block() -> None:
    """Предметы расписания — отдельный приоритетный блок, остальные — вторичный."""
    client = _FakeClient(_homework_json())

    parse_homework_text(
        "матан лаба 3",
        known_subjects=["История", "Математический анализ", "Физическая культура"],
        today=TODAY,
        client=client,
        schedule_subjects=["Математический анализ", "Физическая культура"],
    )

    prompt = client.models.calls[0]["config"].system_instruction

    assert (
        "Предметы из расписания (ПРИОРИТЕТНЫЙ список): "
        "Математический анализ, Физическая культура"
    ) in prompt
    # Остальные предметы — только вторичным списком, в приоритетный не попали.
    assert "Прочие ранее использованные предметы (вторичный список): История" in prompt
    assert prompt.index("ПРИОРИТЕТНЫЙ список") < prompt.index("вторичный список")

    # Жёсткое правило: сокращение/синоним → точное имя из расписания.
    assert "ЖЁСТКОЕ ПРАВИЛО" in prompt
    assert "верни ТОЧНОЕ название из списка расписания" in prompt
    assert "'матан' → 'Математический анализ'" in prompt
    assert "'физра' → 'Физическая культура'" in prompt
    assert "Новый предмет возвращай ТОЛЬКО" in prompt

    # Режим без расписания не активируется: правила обобщения не подмешаны.
    assert "не превращает 'матан'" not in prompt


def test_parse_homework_without_schedule_keeps_previous_prompt() -> None:
    """Пустой/None schedule_subjects — прежний режим без изменений."""
    for schedule_subjects in (None, []):
        client = _FakeClient(_homework_json())
        parse_homework_text(
            "матан стр 5",
            known_subjects=["Математический анализ"],
            today=TODAY,
            client=client,
            schedule_subjects=schedule_subjects,
        )
        prompt = client.models.calls[0]["config"].system_instruction
        assert "ПРИОРИТЕТНЫЙ список" not in prompt
        assert "не превращает 'матан'" in prompt
        assert "ОБЩЕЙ форме" in prompt


def test_parse_homework_passes_both_subject_lists_in_schedule_mode() -> None:
    """В режиме расписания known_subjects остаётся вторичным списком."""
    client = _FakeClient(_homework_json())

    parse_homework_text(
        "матан",
        known_subjects=["История"],
        today=TODAY,
        client=client,
        schedule_subjects=["Математический анализ"],
    )

    prompt = client.models.calls[0]["config"].system_instruction
    assert "История" in prompt
    assert "Математический анализ" in prompt
    assert TODAY.isoformat() in prompt
    assert "subject=null" in prompt


def test_match_homework_subjects_empty_inputs_skip_llm() -> None:
    """Пустые кандидаты или пустое расписание — {} без вызова LLM."""

    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for empty match inputs")

    items = [{"id": 1, "subject": "Матан", "description": "стр 10"}]
    assert (
        match_homework_subjects([], ["Математический анализ"], client=_ExplodingClient())
        == {}
    )
    assert match_homework_subjects(items, [], client=_ExplodingClient()) == {}
    assert match_homework_subjects([], [], client=_ExplodingClient()) == {}


def test_match_homework_subjects_maps_colloquial_name_to_canonical() -> None:
    """Разговорное название → ТОЧНОЕ написание из расписания, а не ответ модели."""
    payload = json.dumps(
        {
            "matches": [
                {"homework_id": 1, "matched_subject": "математический анализ"},
                {"homework_id": 2, "matched_subject": "ФИЗИЧЕСКАЯ КУЛЬТУРА"},
            ]
        }
    )
    client = _FakeClient(payload)
    items = [
        {"id": 1, "subject": "Матан", "description": "стр 10"},
        {"id": 2, "subject": "Физра", "description": "кроссовки"},
    ]

    result = match_homework_subjects(
        items,
        ["Математический анализ", "Физическая культура", "История"],
        client=client,
    )

    assert result == {1: "Математический анализ", 2: "Физическая культура"}
    call = client.models.calls[0]
    assert call["config"].response_schema is SubjectMatchResult
    assert "id=1" in call["contents"]
    assert "Матан" in call["contents"]
    assert "Математический анализ" in call["config"].system_instruction
    assert "ТОЛЬКО при уверенном смысловом совпадении" in call["config"].system_instruction


def test_match_homework_subjects_drops_hallucinations() -> None:
    """Предмет не из расписания и чужой homework_id отбрасываются кодом."""
    payload = json.dumps(
        {
            "matches": [
                {"homework_id": 1, "matched_subject": "Математический анализ"},
                {"homework_id": 1, "matched_subject": "Квантовая химия"},
                {"homework_id": 999, "matched_subject": "История"},
                {"homework_id": 3, "matched_subject": None},
            ]
        }
    )
    client = _FakeClient(payload)
    items = [
        {"id": 1, "subject": None, "description": "купить тетради"},
        {"id": 3, "subject": None, "description": "прочитать главу"},
    ]

    result = match_homework_subjects(
        items, ["Математический анализ", "История"], client=client
    )

    # Галлюцинированный предмет не перетёр верное совпадение, чужой id
    # и matched_subject=None в словарь не попали.
    assert result == {1: "Математический анализ"}


# --- Шаг 29.7: семантический поиск (LLM rerank) ---------------------------


def test_rerank_homework_search_empty_inputs_skip_llm() -> None:
    """Пустой запрос или пустые кандидаты — [] без вызова LLM."""

    class _ExplodingClient:
        @property
        def models(self):
            raise AssertionError("LLM must not be called for empty rerank inputs")

    candidates = [{"id": 1, "subject": "История", "description": "параграф 12"}]
    assert rerank_homework_search("", candidates, client=_ExplodingClient()) == []
    assert rerank_homework_search("   ", candidates, client=_ExplodingClient()) == []
    assert rerank_homework_search("параграф", [], client=_ExplodingClient()) == []


def test_rerank_homework_search_returns_ids_in_model_order() -> None:
    client = _FakeClient(json.dumps({"ordered_ids": [3, 1]}))
    candidates = [
        {"id": 1, "subject": "История", "description": "Параграф 12"},
        {"id": 2, "subject": "Литература", "description": "Сочинение по картине"},
        {"id": 3, "subject": "История", "description": "Параграф 13"},
    ]

    result = rerank_homework_search("история параграфы", candidates, client=client)

    assert result == [3, 1]
    call = client.models.calls[0]
    assert call["contents"] == "история параграфы"
    config = call["config"]
    assert config.response_schema is HomeworkSearchRanking
    assert "история параграфы" in config.system_instruction
    assert "id=1" in config.system_instruction
    assert "id=2" in config.system_instruction
    assert "id=3" in config.system_instruction
    assert "Не придумывай id" in config.system_instruction
    assert "пустой ordered_ids" in config.system_instruction


def test_rerank_homework_search_drops_unknown_and_duplicate_ids() -> None:
    """Выдуманный id и повтор отбрасываются, порядок модели сохраняется."""
    client = _FakeClient(json.dumps({"ordered_ids": [1, 999, 1, 2]}))
    candidates = [
        {"id": 1, "subject": "История", "description": "параграф 12"},
        {"id": 2, "subject": "История", "description": "параграф 13"},
    ]

    assert rerank_homework_search("параграф", candidates, client=client) == [1, 2]


def test_rerank_homework_search_only_unknown_ids_is_parsing_error() -> None:
    """Все id выдуманы — это мусор, а не «ничего не нашлось»."""
    client = _FakeClient(json.dumps({"ordered_ids": [999]}))
    candidates = [
        {"id": 1, "subject": "История", "description": "параграф 12"},
    ]

    with pytest.raises(LLMParsingError):
        rerank_homework_search("параграф", candidates, client=client)


def test_rerank_homework_search_truncates_long_description() -> None:
    """Длинное описание обрезается, чтобы не раздувать prompt."""
    long_text = "а" * 500
    client = _FakeClient(json.dumps({"ordered_ids": []}))
    candidates = [{"id": 1, "subject": "История", "description": long_text}]

    assert rerank_homework_search("параграф", candidates, client=client) == []

    prompt = client.models.calls[0]["config"].system_instruction
    assert "а" * 400 not in prompt
    assert "а" * 300 + "…" in prompt


def test_rerank_homework_search_wraps_transport_error_after_retries() -> None:
    candidates = [
        {"id": 1, "subject": "История", "description": "параграф 12"},
    ]
    client = _ScriptedClient([httpx.ReadTimeout("timed out")] * 3)

    with pytest.raises(LLMUnavailableError):
        rerank_homework_search("параграф", candidates, client=client)

    assert len(client.models.calls) == 3


def _httpx2_remote_protocol_error():
    """Сбой транспорта из httpx2 — собственного форка внутри google-genai 3.x."""
    httpx2 = pytest.importorskip("httpx2")
    return httpx2.RemoteProtocolError("Server disconnected without sending a response")


def test_retries_httpx2_transport_error_then_succeeds() -> None:
    """Обрыв из httpx2 повторяется так же, как обычный httpx.TransportError.

    Живой прогон Шага 18 показал: google-genai 3.x использует httpx2, и его
    TransportError — ДРУГОЙ класс. Без явного учёта такой обрыв вылетал сырым
    исключением вместо LLMUnavailableError.
    """
    client = _ScriptedClient([_httpx2_remote_protocol_error(), _homework_json()])

    result = parse_homework_text(
        "математика 124-126",
        known_subjects=["Математика"],
        today=TODAY,
        client=client,
    )

    assert result.subject == "Математика"
    assert len(client.models.calls) == 2


def test_httpx2_transport_error_turns_into_unavailable() -> None:
    """После исчерпания попыток httpx2-обрыв становится LLMUnavailableError."""
    client = _ScriptedClient([_httpx2_remote_protocol_error()] * 3)

    with pytest.raises(LLMUnavailableError):
        parse_homework_text(
            "математика",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 3


# --- Шаг 21: резервный OpenAI-совместимый провайдер (NVIDIA NIM) ----------


def _configure_fallback_provider(monkeypatch) -> None:
    """Включить резерв через окружение — как в реальном `.env`."""
    monkeypatch.setenv("FALLBACK_LLM_BASE_URL", "https://nim.example/v1/")
    monkeypatch.setenv("FALLBACK_LLM_API_KEY", "test-key")
    monkeypatch.setenv("FALLBACK_LLM_MODEL", "meta/llama-test")
    get_settings.cache_clear()


def _install_fallback_http(monkeypatch, content: str):
    """Подменить httpx.Client транспортом MockTransport и вернуть запросы.

    Сеть не используется: MockTransport отвечает из теста, но запрос
    проходит настоящий путь httpx (URL, заголовки, тело JSON).
    """
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content}}]},
        )

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(parser.httpx, "Client", factory)
    return requests


def _forbid_http(monkeypatch) -> None:
    """Любой HTTP-запрос в тесте — провал: резерв не должен вызываться."""

    def factory(*args, **kwargs):
        raise AssertionError("fallback provider must not be called")

    monkeypatch.setattr(parser.httpx, "Client", factory)


def test_503_switches_to_fallback_provider_for_text(monkeypatch, caplog) -> None:
    """503 у Gemini при настроенном резерве — сразу один вызов, затем NIM."""
    _configure_fallback_provider(monkeypatch)
    requests = _install_fallback_http(monkeypatch, _homework_json())
    client = _ScriptedClient([_server_error_503()])

    with caplog.at_level("WARNING", logger="miracle.llm"):
        result = parse_homework_text(
            "математика 124-126",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert result.subject == "Математика"
    # Резерв настроен — долгих ретраев нет: одна попытка Gemini и переход.
    assert len(client.models.calls) == 1
    assert len(requests) == 1

    request = requests[0]
    # base_url с хвостовым слэшем нормализуется в один /chat/completions.
    assert str(request.url) == "https://nim.example/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body["model"] == "meta/llama-test"
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][1]["content"] == "математика 124-126"
    # JSON-схема pydantic — в системном промпте.
    assert "ParsedHomework" in body["messages"][0]["content"]
    assert "switching to fallback LLM provider" in caplog.text


def test_503_switches_to_fallback_provider_for_photo(monkeypatch) -> None:
    """Фото уходит в резерв как image_url, ужатое до ~1280 px и JPEG."""
    from PIL import Image

    _configure_fallback_provider(monkeypatch)
    payload = "```json\n" + json.dumps(
        {"slots": [{"weekday": 0, "subject": "физика", "week_type": "every"}]}
    ) + "\n```"
    requests = _install_fallback_http(monkeypatch, payload)
    client = _ScriptedClient([_server_error_503()])

    result = parse_schedule_image(
        _image_bytes(size=(3000, 2000)),
        "image/jpeg",
        known_subjects=["Физика"],
        client=client,
    )

    assert [(s.weekday, s.subject, s.week_type) for s in result.slots] == [
        (0, "Физика", "every")
    ]
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    user_content = body["messages"][1]["content"]
    assert isinstance(user_content, list)
    assert any(
        part["type"] == "text" and "Распознай" in part["text"]
        for part in user_content
    )

    image_part = next(
        part for part in user_content if part["type"] == "image_url"
    )
    data_url = image_part["image_url"]["url"]
    assert data_url.startswith("data:image/jpeg;base64,")
    prepared = base64.b64decode(data_url.split(",", 1)[1])
    with Image.open(io.BytesIO(prepared)) as image:
        assert image.mode == "RGB"
        assert max(image.size) <= parser.FALLBACK_MAX_IMAGE_SIDE
        # 3000×2000 -> 1800×1200 (Gemini) -> 1280×853 (резерв).
        assert image.size == (1280, 853)
    # Схема расписания тоже ушла в системный промпт.
    assert "ParsedSchedule" in body["messages"][0]["content"]


def test_without_fallback_provider_keeps_retries_and_skips_http(monkeypatch) -> None:
    """Без FALLBACK_LLM_* поведение прежнее: 3 попытки и никакого HTTP."""
    for name in (
        "FALLBACK_LLM_BASE_URL",
        "FALLBACK_LLM_API_KEY",
        "FALLBACK_LLM_MODEL",
    ):
        # Пустая переменная перекрывает `.env` (см. `_no_fallback_provider`).
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()
    _forbid_http(monkeypatch)
    client = _ScriptedClient([_server_error_503()] * 3)

    with pytest.raises(LLMUnavailableError):
        parse_homework_text(
            "математика",
            known_subjects=["Математика"],
            today=TODAY,
            client=client,
        )

    assert len(client.models.calls) == 3
    assert parser._fallback_provider_config() is None


def test_fallback_provider_handles_subject_matching(monkeypatch) -> None:
    """Резерв работает для всех схем, а не только для ДЗ."""
    _configure_fallback_provider(monkeypatch)
    payload = json.dumps(
        {"matches": [{"homework_id": 1, "matched_subject": "Математический анализ"}]}
    )
    requests = _install_fallback_http(monkeypatch, payload)
    client = _ScriptedClient([_server_error_503()])

    result = match_homework_subjects(
        [{"id": 1, "subject": "Матан", "description": "стр 10"}],
        ["Математический анализ", "История"],
        client=client,
    )

    assert result == {1: "Математический анализ"}
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert "SubjectMatchResult" in body["messages"][0]["content"]
    assert "id=1" in body["messages"][1]["content"]


def test_fallback_provider_http_error_turns_into_unavailable(monkeypatch, caplog) -> None:
    """Не-2xx от резерва — LLMUnavailableError, а не сырое исключение httpx."""
    _configure_fallback_provider(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"error": "bad gateway"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(parser.httpx, "Client", factory)
    client = _ScriptedClient([_server_error_503()])

    with caplog.at_level("ERROR", logger="miracle.llm"):
        with pytest.raises(LLMUnavailableError):
            parse_homework_text(
                "математика",
                known_subjects=["Математика"],
                today=TODAY,
                client=client,
            )

    assert "Fallback LLM provider failed" in caplog.text
    assert "502" in caplog.text
