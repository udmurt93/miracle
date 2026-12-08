"""Шаг 25.1: профиль участника и закрытие legacy-авторизации."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from backend.app.config import get_settings

BOT_TOKEN = "123456:STEP25-TOKEN"
AUTH_SECRET = "step25-auth-secret"
INTERNAL_SECRET = "step25-internal-secret"


def _init_data(user_id: int, *, first_name: str | None, username: str | None) -> str:
    user: dict = {"id": user_id}
    if first_name is not None:
        user["first_name"] = first_name
    if username is not None:
        user["username"] = username
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAE",
        "user": json.dumps(user),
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
def env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("AUTH_SECRET", AUTH_SECRET)
    monkeypatch.setenv("INTERNAL_API_SECRET", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _auth(client, user_id: int, first_name="Иван", username=None) -> str:
    response = client.post(
        "/auth/telegram",
        json={
            "init_data": _init_data(
                user_id,
                first_name=first_name,
                username=username if username is not None else f"user{user_id}",
            )
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_auth_saves_first_name_and_username_and_members_show_them(client) -> None:
    token = _auth(client, 7001, first_name="  Иван  ", username="@ivan")
    headers = _bearer(token)
    created = client.post("/groups", json={}, headers=headers)
    assert created.status_code == 200, created.text

    members = client.get("/groups/members", headers=headers)
    assert members.status_code == 200, members.text
    assert members.json()[0]["first_name"] == "Иван"
    assert members.json()[0]["username"] == "ivan"


def test_patch_users_me_updates_and_normalizes(client) -> None:
    token = _auth(client, 7002, first_name="Иван", username="ivan")
    headers = _bearer(token)

    response = client.patch(
        "/users/me",
        json={"first_name": "", "username": "@new_name"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "telegram_user_id": 7002,
        "vk_user_id": None,
        "first_name": None,
        "username": "new_name",
    }

    # Непереданное поле не меняется.
    untouched = client.patch(
        "/users/me", json={"username": "other"}, headers=headers
    )
    assert untouched.status_code == 200, untouched.text
    assert untouched.json()["first_name"] is None
    assert untouched.json()["username"] == "other"


def test_patch_users_me_works_for_legacy_auth(client) -> None:
    client.post("/groups", json={"telegram_user_id": 7003})

    response = client.patch(
        "/users/me",
        params={"telegram_user_id": 7003},
        json={"first_name": "Пётр", "username": "@petr"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["first_name"] == "Пётр"
    assert response.json()["username"] == "petr"


def test_legacy_auth_requires_internal_secret(client, monkeypatch) -> None:
    token = _auth(client, 7004)
    headers = _bearer(token)
    created = client.post("/groups", json={}, headers=headers)
    assert created.status_code == 200, created.text

    monkeypatch.setenv("INTERNAL_API_SECRET", INTERNAL_SECRET)
    get_settings.cache_clear()

    legacy = {"telegram_user_id": 7004}
    endpoints = [
        ("get", "/groups/me", None),
        ("get", "/homework", None),
        ("get", "/schedule", None),
        ("get", "/notifications/settings", None),
        ("patch", "/users/me", {}),
    ]

    for method, path, body in endpoints:
        kwargs = {"params": legacy}
        if body is not None:
            kwargs["json"] = body

        missing = getattr(client, method)(path, **kwargs)
        assert missing.status_code == 401, (method, path, missing.text)

        wrong = getattr(client, method)(
            path, headers={"X-Internal-Secret": "wrong"}, **kwargs
        )
        assert wrong.status_code == 401, (method, path, wrong.text)

        allowed = getattr(client, method)(
            path, headers={"X-Internal-Secret": INTERNAL_SECRET}, **kwargs
        )
        assert allowed.status_code == 200, (method, path, allowed.text)

        # Bearer-путь не требует X-Internal-Secret.
        bearer_kwargs = {"headers": headers}
        if body is not None:
            bearer_kwargs["json"] = body
        bearer = getattr(client, method)(path, **bearer_kwargs)
        assert bearer.status_code == 200, (method, path, bearer.text)


def test_homework_field_length_limits(client) -> None:
    client.post("/groups", json={"telegram_user_id": 7005})
    base = {
        "telegram_user_id": 7005,
        "raw_text": "математика",
        "subject": "Математика",
        "description": "№1",
        "deadline": None,
    }

    long_description = client.post(
        "/homework", json={**base, "description": "x" * 4001}
    )
    assert long_description.status_code == 422

    long_subject = client.post(
        "/homework", json={**base, "subject": "s" * 151}
    )
    assert long_subject.status_code == 422

    long_raw_text = client.post(
        "/homework", json={**base, "raw_text": "r" * 8001}
    )
    assert long_raw_text.status_code == 422


def test_schedule_subject_length_limit(client) -> None:
    client.post("/groups", json={"telegram_user_id": 7006})

    response = client.post(
        "/schedule",
        json={
            "telegram_user_id": 7006,
            "weekday": 0,
            "subject": "s" * 151,
        },
    )

    assert response.status_code == 422
