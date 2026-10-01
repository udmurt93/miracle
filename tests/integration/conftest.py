import pytest
from fastapi.testclient import TestClient

from backend.app.db import get_db
from backend.app.main import app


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
