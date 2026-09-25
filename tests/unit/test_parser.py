import json
from datetime import date

import pytest

from backend.app.llm import parser
from backend.app.llm.parser import LLMParsingError, parse_homework_text
from backend.app.llm.schemas import ParsedHomework

TODAY = date(2026, 9, 25)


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
