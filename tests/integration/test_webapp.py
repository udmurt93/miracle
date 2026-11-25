"""Интеграционные тесты раздачи Mini App и dev-входа.

Сеть не используется: TestClient ходит только во внутренние роуты, статика
читается с диска. dev-вход проверяется в обоих состояниях флага — выключен и
включён.
"""

from __future__ import annotations

import pytest

from backend.app.config import get_settings


@pytest.fixture
def webapp_env(monkeypatch: pytest.MonkeyPatch):
    """Детерминированные настройки: секрет есть, dev-режим выключен."""
    monkeypatch.setenv("AUTH_SECRET", "test-webapp-secret")
    monkeypatch.setenv("WEBAPP_DEV_MODE", "false")
    monkeypatch.setenv("WEBAPP_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# --- Статика Mini App ---


def test_app_index_is_served_with_async_telegram_sdk(client, webapp_env) -> None:
    response = client.get("/app")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    html = response.text
    assert 'src="https://telegram.org/js/telegram-web-app.js" async' in html
    assert 'type="module" src="/app/js/app.js"' in html
    assert '/app/css/styles.css' in html
    assert 'viewport-fit=cover' in html

    assert client.get("/app/").status_code == 200


def test_app_static_assets_are_served(client, webapp_env) -> None:
    css = client.get("/app/css/styles.css")
    assert css.status_code == 200
    assert "--bg" in css.text
    assert "prefers-color-scheme" in css.text

    js = client.get("/app/js/app.js")
    assert js.status_code == 200
    assert "bootstrap" in js.text

    platform = client.get("/app/js/platform.js")
    assert platform.status_code == 200
    assert "waitForPlatform" in platform.text


# --- dev-вход ---


def test_dev_auth_is_404_when_disabled(client, webapp_env) -> None:
    response = client.post(
        "/auth/dev", json={"telegram_user_id": 1001, "username": "dev"}
    )
    assert response.status_code == 404


def test_dev_auth_issues_working_bearer_token(client, webapp_env, monkeypatch) -> None:
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    get_settings.cache_clear()

    response = client.post(
        "/auth/dev", json={"telegram_user_id": 1001, "username": "dev"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["telegram_user_id"] == 1001
    assert payload["username"] == "dev"
    assert payload["group_id"] is None
    assert payload["token_type"] == "bearer"
    assert payload["access_token"]

    headers = {"Authorization": f"Bearer {payload['access_token']}"}

    created = client.post(
        "/groups", headers=headers, json={"full_name": "Dev User"}
    )
    assert created.status_code == 200, created.text
    assert created.json()["is_owner"] is True

    me = client.get("/groups/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["invite_code"] == created.json()["invite_code"]
