import pytest
from fastapi.testclient import TestClient

from backend.app.db import get_db
from backend.app.main import app
from backend.app.routers import schedule as schedule_router


@pytest.fixture
def client(session_factory):
    """TestClient с БД, подменённой на общую SQLite-сессию теста."""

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
def _no_real_subject_match(monkeypatch):
    """По умолчанию не звать LLM для перепривязки старых ДЗ (Шаг 18).

    `POST /schedule` и `POST /schedule/bulk` с `scope="group"` после
    сохранения слотов пытаются сопоставить старые задания с новым
    расписанием через Gemini. Реальные сетевые запросы в интеграционных
    тестах недопустимы (и медленны), поэтому по умолчанию сопоставление — не
    более чем заглушка «совпадений нет». Тесты, которым нужен конкретный
    результат, переопределяют этот мок в теле теста (monkeypatch в тесте
    побеждает, потому что autouse-фикстуры отрабатывают раньше).
    """
    monkeypatch.setattr(
        schedule_router, "match_homework_subjects", lambda *args, **kwargs: {}
    )
