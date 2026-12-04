"""Healthcheck с проверкой БД (Шаг 26.1)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.db import get_db
from backend.app.main import app


def test_health_ok_when_database_responds(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_returns_503_when_database_is_down(client: TestClient) -> None:
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("connection refused")

    def broken_db():
        yield BrokenSession()

    app.dependency_overrides[get_db] = broken_db
    try:
        response = client.get("/health")
    finally:
        # conftest.client восстановит свой override при выходе, но вернём
        # рабочую зависимость сразу, чтобы не влиять на другие тесты.
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "detail": "database unavailable",
    }
