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
    parse_homework_text,
    parse_schedule_image,
    parse_schedule_text,
)
from backend.app.llm.schemas import (
    DuplicateCheckResult,
    ParsedHomework,
    ParsedSchedule,
    ParsedScheduleSlot,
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


def test_schedule_drops_duplicates_and_blank_subjects() -> None:
    payload = json.dumps(
        {
            "slots": [
                {"weekday": 0, "subject": "Математика", "week_type": "every"},
                {"weekday": 0, "subject": "  математика ", "week_type": "every"},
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


def test_schedule_image_passes_bytes_and_mime_type() -> None:
    payload = json.dumps({"slots": [{"weekday": 4, "subject": "физика"}]})
    client = _FakeClient(payload)
    image_bytes = b"\x89PNG\r\n\x1a\n fake image bytes"

    result = parse_schedule_image(
        image_bytes,
        "image/png",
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
    assert part.inline_data.data == image_bytes
    assert part.inline_data.mime_type == "image/png"
    assert client.models.calls[0]["config"].response_schema is ParsedSchedule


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


# --- Шаг 14.1: чтение таблиц ----------------------------------------------


def _zip_bytes(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _xlsx_bytes(
    rows_xml: str,
    shared_strings: list[str],
    sheet_name: str = "xl/worksheets/sheet1.xml",
) -> bytes:
    shared_items = "".join(f"<si><t>{item}</t></si>" for item in shared_strings)
    return _zip_bytes(
        {
            "xl/sharedStrings.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"{shared_items}</sst>"
            ),
            sheet_name: (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/'
                'spreadsheetml/2006/main">'
                f"<sheetData>{rows_xml}</sheetData></worksheet>"
            ),
        }
    )


def test_extract_csv_utf8_with_bom_and_semicolon() -> None:
    """Excel-овский CSV: BOM, ';' как разделитель и пустая строка внутри."""
    content = "День;Предмет\nПонедельник;Математика\n\nСреда;Физика\n"
    table = extract_text_from_table(content.encode("utf-8-sig"), "schedule.csv")

    assert table == "День | Предмет\nПонедельник | Математика\nСреда | Физика"


def test_extract_csv_cp1251() -> None:
    content = "День;Предмет\nВторник;История\n"
    table = extract_text_from_table(content.encode("cp1251"), "schedule.CSV")

    assert table == "День | Предмет\nВторник | История"


def test_extract_csv_unknown_encoding_does_not_crash() -> None:
    """Неизвестная кодировка не должна ронять импорт: битые байты заменяются."""
    # 0x98 не определён ни в utf-8, ни в cp1251 — раньше здесь был ValueError.
    table = extract_text_from_table(b"\x98 abc", "schedule.csv")

    assert "abc" in table
    assert "�" in table


def test_extract_xlsx_reads_shared_strings_inline_and_numbers() -> None:
    rows_xml = (
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="s"><v>1</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="s"><v>0</v></c>'
        '<c r="B2" t="s"><v>2</v></c>'
        '<c r="C2"><v>3</v></c>'
        "</row>"
        '<row r="3">'
        '<c r="A3" t="inlineStr"><is><t>Вторник</t></is></c>'
        "</row>"
    )
    data = _xlsx_bytes(rows_xml, ["День", "Предмет", "Математика"])

    table = extract_text_from_table(data, "schedule.xlsx")

    assert table.splitlines() == [
        "День | Предмет",
        "День | Математика | 3",
        "Вторник",
    ]


def test_extract_xlsx_without_shared_strings_still_reads_numbers() -> None:
    rows_xml = '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>2</v></c></row>'
    data = _zip_bytes(
        {
            "xl/worksheets/sheet1.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/'
                'spreadsheetml/2006/main">'
                f"<sheetData>{rows_xml}</sheetData></worksheet>"
            )
        }
    )

    assert extract_text_from_table(data, "schedule.xlsx") == "1 | 2"


def test_extract_xlsx_reads_all_sheets_in_numeric_order() -> None:
    def sheet(rows: str) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main">'
            f"<sheetData>{rows}</sheetData></worksheet>"
        )

    data = _zip_bytes(
        {
            "xl/worksheets/sheet10.xml": sheet(
                '<row r="1"><c r="A1" t="inlineStr"><is><t>Десятый</t></is></c></row>'
            ),
            "xl/worksheets/sheet2.xml": sheet(
                '<row r="1"><c r="A1" t="inlineStr"><is><t>Второй</t></is></c></row>'
            ),
        }
    )

    assert extract_text_from_table(data, "schedule.xlsx").splitlines() == [
        "Второй",
        "Десятый",
    ]


def test_extract_table_rejects_broken_and_unsupported_files() -> None:
    with pytest.raises(ValueError):
        extract_text_from_table(b"not a zip", "schedule.xlsx")
    with pytest.raises(ValueError):
        extract_text_from_table(b"", "schedule.csv")
    with pytest.raises(ValueError):
        extract_text_from_table(b"a,b", "schedule.xls")
    with pytest.raises(ValueError):
        extract_text_from_table(b"a,b", "schedule.pdf")
    with pytest.raises(ValueError):
        extract_text_from_table(b"\n\n", "schedule.csv")
