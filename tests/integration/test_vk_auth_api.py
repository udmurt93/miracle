"""VK Mini App auth и кросс-платформенный API (Шаг 27.1)."""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import date, datetime, timezone
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.routers import notifications as notifications_router

APP_SECRET = "vk-step27-secret"
APP_ID = 51234567
TG_ID = 9101
VK_ID = 8101
TRIGGER = date(2026, 1, 10)
NOW_UTC = datetime(2026, 1, 10, 16, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def auth_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:VK-STEP27-TOKEN")
    monkeypatch.setenv("AUTH_SECRET", "vk-step27-auth-secret")
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    monkeypatch.setenv("INTERNAL_API_SECRET", "")
    monkeypatch.setenv("VK_APP_SECRET", APP_SECRET)
    monkeypatch.setenv("VK_APP_ID", str(APP_ID))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _sign(params: dict[str, str], secret: str = APP_SECRET) -> str:
    """Подпись по URL-encoded строке отсортированных `vk_`-параметров."""
    vk_pairs = sorted(
        (key, value) for key, value in params.items() if key.startswith("vk_")
    )
    data_check_string = urlencode(vk_pairs)
    digest = hmac.new(
        secret.encode(), data_check_string.encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _sign_decoded(params: dict[str, str], secret: str = APP_SECRET) -> str:
    """Подпись по «сырой» (декодированной) строке — так VK не подписывает."""
    data_check_string = "&".join(
        f"{key}={value}"
        for key, value in sorted(params.items())
        if key.startswith("vk_")
    )
    digest = hmac.new(
        secret.encode(), data_check_string.encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _launch_params(
    *,
    user_id: int = VK_ID,
    app_id: int = APP_ID,
    secret: str = APP_SECRET,
    extra: dict[str, str] | None = None,
) -> str:
    params = {
        "vk_app_id": str(app_id),
        "vk_user_id": str(user_id),
        "vk_language": "ru",
        "vk_first_name": "Иван",
    }
    params.update(extra or {})
    params["sign"] = _sign(params, secret)
    return urlencode(params)


def _launch_params_decoded_sign(
    *,
    user_id: int = VK_ID,
    app_id: int = APP_ID,
    extra: dict[str, str] | None = None,
) -> str:
    """Launch params с подписью по декодированной строке (должны отклоняться)."""
    params = {
        "vk_app_id": str(app_id),
        "vk_user_id": str(user_id),
        "vk_language": "ru",
        "vk_first_name": "Иван",
    }
    params.update(extra or {})
    params["sign"] = _sign_decoded(params)
    return urlencode(params)


def _vk_token(client: TestClient, user_id: int = VK_ID) -> str:
    response = client.post(
        "/auth/vk",
        json={
            "launch_params": _launch_params(user_id=user_id),
            "first_name": "Ваня",
            "username": "@vk_user",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _telegram_token(client: TestClient, telegram_user_id: int = TG_ID) -> str:
    response = client.post(
        "/auth/dev", json={"telegram_user_id": telegram_user_id, "username": "tg"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_vk_auth_returns_platform_identity(client: TestClient) -> None:
    response = client.post(
        "/auth/vk",
        json={
            "launch_params": _launch_params(),
            "first_name": "Ваня",
            "username": "@vk_user",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["telegram_user_id"] is None
    assert payload["vk_user_id"] == VK_ID
    assert payload["username"] == "vk_user"
    assert payload["group_id"] is None
    assert payload["access_token"]


def test_vk_auth_without_secret_is_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VK_APP_SECRET", "")
    get_settings.cache_clear()

    response = client.post("/auth/vk", json={"launch_params": _launch_params()})

    assert response.status_code == 503


def test_vk_auth_rejects_bad_signature(client: TestClient) -> None:
    response = client.post(
        "/auth/vk",
        json={"launch_params": _launch_params(secret="wrong-secret")},
    )

    assert response.status_code == 401


def test_vk_auth_accepts_empty_vk_param(client: TestClient) -> None:
    response = client.post(
        "/auth/vk",
        json={
            "launch_params": _launch_params(
                extra={"vk_access_token_settings": ""}
            )
        },
    )

    assert response.status_code == 200, response.text


def test_vk_auth_accepts_urlencoded_comma_list(client: TestClient) -> None:
    response = client.post(
        "/auth/vk",
        json={
            "launch_params": _launch_params(
                extra={"vk_access_token_settings": "friends,notify"}
            )
        },
    )

    assert response.status_code == 200, response.text


def test_vk_auth_rejects_decoded_comma_list_signature(client: TestClient) -> None:
    response = client.post(
        "/auth/vk",
        json={
            "launch_params": _launch_params_decoded_sign(
                extra={"vk_access_token_settings": "friends,notify"}
            )
        },
    )

    assert response.status_code == 401


def test_vk_auth_rejects_foreign_app_id(client: TestClient) -> None:
    response = client.post(
        "/auth/vk", json={"launch_params": _launch_params(app_id=1)}
    )

    assert response.status_code == 401


def test_vk_bearer_manages_group(client: TestClient) -> None:
    token = _vk_token(client)
    headers = _headers(token)

    created = client.post("/groups", json={"full_name": "Ваня"}, headers=headers)
    assert created.status_code == 200, created.text
    assert created.json()["invite_code"]

    me = client.get("/groups/me", headers=headers)
    assert me.status_code == 200, me.text

    members = client.get("/groups/members", headers=headers)
    assert members.status_code == 200, members.text
    assert [(row["telegram_user_id"], row["vk_user_id"]) for row in members.json()] == [
        (None, VK_ID)
    ]


def test_vk_bearer_rejects_foreign_telegram_id(client: TestClient) -> None:
    token = _vk_token(client)

    response = client.get(
        "/groups/me", params={"telegram_user_id": TG_ID}, headers=_headers(token)
    )

    assert response.status_code == 403


def test_cross_platform_group_members_and_homework(client: TestClient) -> None:
    vk_headers = _headers(_vk_token(client))
    created = client.post("/groups", json={"full_name": "Ваня"}, headers=vk_headers)
    assert created.status_code == 200, created.text
    invite_code = created.json()["invite_code"]

    joined = client.post(
        "/groups/join",
        json={
            "telegram_user_id": TG_ID,
            "full_name": "Иван",
            "invite_code": invite_code,
        },
    )
    assert joined.status_code == 200, joined.text

    members = client.get("/groups/members", headers=vk_headers)
    assert members.status_code == 200, members.text
    by_platform = {
        (row["telegram_user_id"], row["vk_user_id"]): row for row in members.json()
    }
    assert (TG_ID, None) in by_platform
    assert (None, VK_ID) in by_platform

    homework = client.post(
        "/homework",
        json={
            "raw_text": "математика №5",
            "subject": "Математика",
            "description": "№5",
            "deadline": "2026-01-12",
        },
        headers=vk_headers,
    )
    assert homework.status_code == 200, homework.text

    listed = client.get(
        "/homework",
        params={"telegram_user_id": TG_ID, "include_archived": "true"},
    )
    assert listed.status_code == 200, listed.text
    assert [item["description"] for item in listed.json()] == ["№5"]


def test_vk_user_can_join_and_leave_group(client: TestClient) -> None:
    created = client.post("/groups", json={"telegram_user_id": 9201})
    assert created.status_code == 200, created.text
    invite_code = created.json()["invite_code"]

    joined = client.post(
        "/groups/join", json={"vk_user_id": VK_ID, "invite_code": invite_code}
    )
    assert joined.status_code == 200, joined.text

    members = client.get("/groups/members", params={"vk_user_id": VK_ID})
    assert members.status_code == 200, members.text
    assert VK_ID in {row["vk_user_id"] for row in members.json()}

    left = client.post("/groups/leave", json={"vk_user_id": VK_ID})
    assert left.status_code == 200, left.text
    assert left.json() == {"left": True}


def test_due_notifications_filter_by_platform(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    vk_headers = _headers(_vk_token(client))
    client.post("/groups", json={"full_name": "Ваня"}, headers=vk_headers)
    client.post(
        "/homework",
        json={
            "raw_text": "математика №5",
            "subject": "Математика",
            "description": "№5",
            "deadline": TRIGGER.replace(day=11).isoformat(),
        },
        headers=vk_headers,
    )
    client.patch(
        "/notifications/settings",
        json={"notify_time": "19:00", "days_before": [1], "include_overdue": True},
        headers=vk_headers,
    )

    tg_headers = _headers(_telegram_token(client))
    client.post("/groups", json={"full_name": "Иван"}, headers=tg_headers)
    client.post(
        "/homework",
        json={
            "raw_text": "физика №1",
            "subject": "Физика",
            "description": "№1",
            "deadline": TRIGGER.replace(day=11).isoformat(),
        },
        headers=tg_headers,
    )
    client.patch(
        "/notifications/settings",
        json={"notify_time": "19:00", "days_before": [1], "include_overdue": True},
        headers=tg_headers,
    )

    monkeypatch.setattr(notifications_router, "_utc_now", lambda: NOW_UTC)

    vk_only = client.get("/notifications/due", params={"platform": "vk"})
    assert vk_only.status_code == 200, vk_only.text
    assert [(row["telegram_user_id"], row["vk_user_id"]) for row in vk_only.json()] == [
        (None, VK_ID)
    ]

    tg_only = client.get("/notifications/due", params={"platform": "telegram"})
    assert tg_only.status_code == 200, tg_only.text
    assert [(row["telegram_user_id"], row["vk_user_id"]) for row in tg_only.json()] == [
        (TG_ID, None)
    ]

    everyone = client.get("/notifications/due")
    assert everyone.status_code == 200, everyone.text
    assert len(everyone.json()) == 2


def test_root_redirects_to_webapp(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"] == "/app"
