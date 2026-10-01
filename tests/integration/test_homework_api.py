from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.app.llm.schemas import ParsedHomework
from backend.app.routers import homework as homework_router

# telegram_user_id владельца группы, создаваемой фикстурой owner_client.
OWNER_TG_ID = 777


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch):
    """По умолчанию замокать проверку дубликатов: без этого POST уходит в сеть.

    Тесты, которым нужен конкретный результат, переопределяют мок сами.
    """
    monkeypatch.setattr(homework_router, "check_duplicate", lambda *args, **kwargs: None)


@pytest.fixture
def owner_client(client: TestClient) -> TestClient:
    """Клиент, у которого уже есть группа и права владельца (can_post=True)."""
    response = client.post(
        "/groups",
        json={"telegram_user_id": OWNER_TG_ID, "full_name": "Иван"},
    )
    assert response.status_code == 200, response.text
    return client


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
            "telegram_user_id": OWNER_TG_ID,
            "raw_text": "математика стр 10 номер 5 до 1 октября",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_post_then_get_shows_created_homework(owner_client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="Стр. 10, №5",
        deadline=date(2026, 10, 1),
        needs_clarification=False,
        clarification_question=None,
    )
    fake, calls = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(owner_client)

    assert created["subject"] == "Математика"
    assert created["description"] == "Стр. 10, №5"
    assert created["deadline"] == "2026-10-01"
    assert created["needs_clarification"] is False
    assert created["clarification_question"] is None
    assert created["completed_by"] == []
    assert calls[0]["raw_text"] == "математика стр 10 номер 5 до 1 октября"
    assert calls[0]["known_subjects"] == []

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == created["id"]
    assert items[0]["subject"] == "Математика"
    assert items[0]["description"] == "Стр. 10, №5"


def test_post_passes_known_subjects_to_parser(owner_client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№7",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, calls = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    _create(owner_client)
    _create(owner_client)

    assert calls[0]["known_subjects"] == []
    assert calls[1]["known_subjects"] == ["Математика"]


def test_post_returns_clarification_fields_from_parser(owner_client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject=None,
        description="Решить 45-48",
        deadline=None,
        needs_clarification=True,
        clarification_question="По какому предмету?",
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(owner_client)

    assert created["subject"] is None
    assert created["needs_clarification"] is True
    assert created["clarification_question"] == "По какому предмету?"


def test_toggle_completion_endpoint(owner_client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№1",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)
    created = _create(owner_client)

    toggled_on = owner_client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert toggled_on.status_code == 200, toggled_on.text
    assert toggled_on.json() == {"completed": True}

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.json()[0]["completed_by"] == [OWNER_TG_ID]

    toggled_off = owner_client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert toggled_off.json() == {"completed": False}

    listed_again = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed_again.json()[0]["completed_by"] == []


def test_toggle_unknown_homework_returns_404(owner_client) -> None:
    response = owner_client.post(
        "/homework/9999/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert response.status_code == 404


def test_post_without_group_returns_400(client, monkeypatch) -> None:
    """Пользователь зарегистрирован, но ещё не в группе."""
    client.post("/users/register", json={"telegram_user_id": 501, "full_name": "Без группы"})

    response = client.post(
        "/homework",
        json={"telegram_user_id": 501, "raw_text": "математика стр 1"},
    )
    assert response.status_code == 400


def test_post_by_unknown_user_returns_404(client) -> None:
    response = client.post(
        "/homework",
        json={"telegram_user_id": 123456789, "raw_text": "математика стр 1"},
    )
    assert response.status_code == 404


def test_post_without_posting_permission_returns_403(client, monkeypatch) -> None:
    """Участник группы с owner_only не может публиковать ДЗ."""
    created_group = client.post("/groups", json={"telegram_user_id": 800}).json()
    client.post(
        "/groups/join",
        json={
            "telegram_user_id": 801,
            "full_name": "Пётр",
            "invite_code": created_group["invite_code"],
        },
    )

    response = client.post(
        "/homework",
        json={"telegram_user_id": 801, "raw_text": "математика стр 1"},
    )
    assert response.status_code == 403


def test_get_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 502})

    response = client.get("/homework", params={"telegram_user_id": 502})
    assert response.status_code == 404


def test_get_unknown_user_returns_404(owner_client) -> None:
    response = owner_client.get("/homework", params={"telegram_user_id": 123456})
    assert response.status_code == 404


def test_second_identical_post_is_deduplicated(
    owner_client, monkeypatch, session_factory
) -> None:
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

    first = _create(owner_client)
    assert first["is_duplicate"] is False

    def fake_check(raw_text, candidates, client=None):
        return first["id"]

    monkeypatch.setattr(homework_router, "check_duplicate", fake_check)

    second = _create(owner_client)

    assert second["id"] == first["id"]
    assert second["is_duplicate"] is True

    with session_factory() as session:
        from backend.app.models import HomeworkItem

        assert session.query(HomeworkItem).count() == 1

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert len(listed.json()) == 1


def test_post_without_duplicate_has_flag_false(owner_client, monkeypatch) -> None:
    parsed = ParsedHomework(
        subject="Математика",
        description="№1",
        deadline=None,
        needs_clarification=False,
        clarification_question=None,
    )
    fake, _ = _fake_parse(parsed)
    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    created = _create(owner_client)

    assert created["is_duplicate"] is False
