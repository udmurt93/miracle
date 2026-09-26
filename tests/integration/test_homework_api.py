from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.app.db import get_db
from backend.app.llm.schemas import ParsedHomework
from backend.app.main import app
from backend.app.routers import homework as homework_router


@pytest.fixture
def client(session_factory):
    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch):
    """По умолчанию замокать проверку дубликатов: без этого POST уходит в сеть.

    Тесты, которым нужен конкретный результат, переопределяют мок сами.
    """
    monkeypatch.setattr(homework_router, "check_duplicate", lambda *args, **kwargs: None)


def _fake_parse(parsed: ParsedHomework):
    calls: list[dict] = []

    def fake(raw_text, known_subjects, today, client=None):
        calls.append(
            {
                "raw_text": raw_text,
                "known_subjects": known_subjects,
                "today": today,
            }
        )
        return parsed

    return fake, calls


def _create(client: TestClient) -> dict:
    response = client.post(
        "/homework",
        json={
            "telegram_chat_id": 555,
            "telegram_user_id": 777,
            "user_full_name": "Иван",
            "raw_text": "математика стр 10 номер 5 до 1 октября",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_post_then_get_shows_created_homework(client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="Стр. 10, №5",
        deadline=date(2026, 10, 1),
        needs_clarification=False,
        clarification_question=None,
    )
    fake, calls = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(client)

    assert created["subject"] == "Математика"
    assert created["description"] == "Стр. 10, №5"
    assert created["deadline"] == "2026-10-01"
    assert created["needs_clarification"] is False
    assert created["clarification_question"] is None
    assert created["completed_by"] == []
    assert calls[0]["raw_text"] == "математика стр 10 номер 5 до 1 октября"
    assert calls[0]["known_subjects"] == []

    listed = client.get("/homework", params={"telegram_chat_id": 555})
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == created["id"]
    assert items[0]["subject"] == "Математика"
    assert items[0]["description"] == "Стр. 10, №5"


def test_post_passes_known_subjects_to_parser(client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№7",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, calls = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    _create(client)
    _create(client)

    assert calls[0]["known_subjects"] == []
    assert calls[1]["known_subjects"] == ["Математика"]


def test_post_returns_clarification_fields_from_parser(client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject=None,
        description="Решить 45-48",
        deadline=None,
        needs_clarification=True,
        clarification_question="По какому предмету?",
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(client)

    assert created["subject"] is None
    assert created["needs_clarification"] is True
    assert created["clarification_question"] == "По какому предмету?"


def test_toggle_completion_endpoint(client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№1",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)
    created = _create(client)

    toggled_on = client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": 777},
    )
    assert toggled_on.status_code == 200, toggled_on.text
    assert toggled_on.json() == {"completed": True}

    listed = client.get("/homework", params={"telegram_chat_id": 555})
    assert listed.json()[0]["completed_by"] == [777]

    toggled_off = client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": 777},
    )
    assert toggled_off.json() == {"completed": False}

    listed_again = client.get("/homework", params={"telegram_chat_id": 555})
    assert listed_again.json()[0]["completed_by"] == []


def test_toggle_unknown_homework_returns_404(client) -> None:
    response = client.post(
        "/homework/9999/toggle-completion",
        params={"telegram_user_id": 777},
    )
    assert response.status_code == 404


def test_get_unknown_chat_returns_empty_list(client) -> None:
    response = client.get("/homework", params={"telegram_chat_id": 123456})
    assert response.status_code == 200
    assert response.json() == []


def test_second_identical_post_is_deduplicated(client, monkeypatch, session_factory) -> None:
    """Второй POST с тем же заданием не создаёт запись, а возвращает первую."""
    parsed = ParsedHomework(
        subject="Математика",
        description="Стр. 10, №5",
        deadline=date(2026, 10, 1),
        needs_clarification=False,
        clarification_question=None,
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    first = _create(client)
    assert first["is_duplicate"] is False

    def fake_check(raw_text, candidates, client=None):
        return first["id"]

    monkeypatch.setattr(homework_router, "check_duplicate", fake_check)

    second = _create(client)

    assert second["id"] == first["id"]
    assert second["is_duplicate"] is True

    with session_factory() as session:
        from backend.app.models import HomeworkItem

        count = session.query(HomeworkItem).count()
        assert count == 1

    listed = client.get("/homework", params={"telegram_chat_id": 555})
    assert len(listed.json()) == 1


def test_post_without_duplicate_has_flag_false(client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№1",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(client)

    assert created["is_duplicate"] is False
