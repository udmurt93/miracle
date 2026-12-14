"""Интеграционные тесты авторизации Mini App и QR-приглашения."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from backend.app.config import get_settings

BOT_TOKEN = "123456:TEST-TOKEN"
AUTH_SECRET = "test-auth-secret"
BOT_USERNAME = "MiracleTracker_bot"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _init_data(user_id: int, *, auth_date: int | None = None) -> str:
    fields = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAE",
        "user": json.dumps(
            {"id": user_id, "first_name": "Иван", "username": f"user{user_id}"}
        ),
    }
    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
    ).digest()
    fields["hash"] = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()
    return urlencode(fields)


@pytest.fixture(autouse=True)
def auth_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("AUTH_SECRET", AUTH_SECRET)
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", BOT_USERNAME)
    monkeypatch.setenv("VK_GROUP_ID", "555")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _token(client, telegram_user_id: int) -> str:
    response = client.post(
        "/auth/telegram",
        json={"init_data": _init_data(telegram_user_id)},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_auth_telegram_returns_bearer_and_registers_user(client) -> None:
    response = client.post(
        "/auth/telegram",
        json={"init_data": _init_data(5001)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 86400
    assert body["telegram_user_id"] == 5001
    assert body["username"] == "user5001"
    assert body["group_id"] is None
    assert body["access_token"]


def test_auth_telegram_rejects_invalid_signature(client) -> None:
    init_data = _init_data(5001).replace("%22id%22%3A+5001", "%22id%22%3A+5002")

    response = client.post("/auth/telegram", json={"init_data": init_data})

    assert response.status_code == 401


def test_auth_telegram_requires_configured_bot_token(client, monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    get_settings.cache_clear()

    response = client.post(
        "/auth/telegram",
        json={"init_data": _init_data(5001)},
    )

    assert response.status_code == 503


def test_miniapp_flow_with_bearer_only(client) -> None:
    token = _token(client, 5001)
    headers = _bearer(token)

    created = client.post("/groups", json={"full_name": "Иван"}, headers=headers)
    assert created.status_code == 200, created.text
    group = created.json()
    assert group["invite_link"] == (
        f"https://t.me/{BOT_USERNAME}?start=join_{group['invite_code']}"
    )
    assert group["vk_invite_link"] == (
        f"https://vk.com/write-555?ref=join_{group['invite_code']}"
    )

    me = client.get("/groups/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["invite_code"] == group["invite_code"]

    schedule = client.get("/schedule", headers=headers)
    assert schedule.status_code == 200, schedule.text
    assert schedule.json() == []

    saved = client.post(
        "/homework",
        json={
            "raw_text": "матан №5",
            "subject": "Математика",
            "description": "№5",
            "deadline": None,
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text

    listed = client.get("/homework", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [item["subject"] for item in listed.json()] == ["Математика"]


def test_bearer_rejects_foreign_explicit_id(client) -> None:
    token = _token(client, 5001)
    client.post("/groups", json={}, headers=_bearer(token))

    response = client.get(
        "/groups/me",
        params={"telegram_user_id": 9999},
        headers=_bearer(token),
    )

    assert response.status_code == 403


def test_request_without_bearer_and_without_id_is_401(client) -> None:
    response = client.get("/groups/me")

    assert response.status_code == 401


def test_qr_endpoint_works_with_bearer_and_legacy_id(client) -> None:
    token = _token(client, 5001)
    group = client.post("/groups", json={}, headers=_bearer(token)).json()

    with_bearer = client.get("/groups/me/qr", headers=_bearer(token))
    assert with_bearer.status_code == 200
    assert with_bearer.headers["content-type"] == "image/png"
    assert with_bearer.content.startswith(PNG_SIGNATURE)

    legacy = client.get(
        "/groups/me/qr", params={"telegram_user_id": 5001}
    )
    assert legacy.status_code == 200
    assert legacy.content.startswith(PNG_SIGNATURE)
    assert group["invite_code"]


def test_qr_endpoint_404_without_group(client) -> None:
    token = _token(client, 5002)

    response = client.get("/groups/me/qr", headers=_bearer(token))

    assert response.status_code == 404
