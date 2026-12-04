"""Интеграционные тесты API уведомлений (Шаг 24.1)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.routers import notifications as notifications_router

TRIGGER = date(2026, 1, 10)
# 19:00 по Москве (UTC+3) = 16:00 UTC.
NOW_UTC = datetime(2026, 1, 10, 16, 0, tzinfo=timezone.utc)
TG_ID = 7001


@pytest.fixture(autouse=True)
def auth_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST-TOKEN")
    monkeypatch.setenv("AUTH_SECRET", "test-auth-secret")
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    monkeypatch.setenv("INTERNAL_API_SECRET", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _token(client: TestClient, telegram_user_id: int = TG_ID) -> str:
    response = client.post(
        "/auth/dev", json={"telegram_user_id": telegram_user_id}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _group_client(client: TestClient, telegram_user_id: int = TG_ID) -> dict[str, str]:
    """Bearer-заголовки пользователя, у которого уже есть группа."""
    headers = _headers(_token(client, telegram_user_id))
    response = client.post(
        "/groups", json={"full_name": "Иван"}, headers=headers
    )
    assert response.status_code == 200, response.text
    return headers


def _create_homework(
    client: TestClient, headers: dict[str, str], deadline: date
) -> dict:
    response = client.post(
        "/homework",
        json={
            "raw_text": "математика №5",
            "subject": "Математика",
            "description": "№5",
            "deadline": deadline.isoformat(),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_get_default_settings(client: TestClient) -> None:
    headers = _group_client(client)

    response = client.get("/notifications/settings", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "enabled": True,
        "notify_time": "19:00",
        "days_before": [1],
        "include_overdue": True,
        "timezone_offset_minutes": 180,
        "timezone_is_manual": False,
    }


def test_patch_settings_updates_fields(client: TestClient) -> None:
    headers = _group_client(client)

    response = client.patch(
        "/notifications/settings",
        json={
            "enabled": False,
            "notify_time": "08:30",
            "days_before": [3, 1, 1],
            "include_overdue": False,
            "timezone_offset_minutes": 300,
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is False
    assert body["notify_time"] == "08:30"
    assert body["days_before"] == [1, 3]
    assert body["include_overdue"] is False
    assert body["timezone_offset_minutes"] == 300
    # Ручная установка пояса включает флаг ручного режима.
    assert body["timezone_is_manual"] is True


def test_patch_rejects_invalid_values(client: TestClient) -> None:
    headers = _group_client(client)

    assert (
        client.patch(
            "/notifications/settings",
            json={"notify_time": "25:00"},
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/notifications/settings",
            json={"days_before": [5]},
            headers=headers,
        ).status_code
        == 422
    )


def test_auto_timezone_respects_manual_flag(client: TestClient) -> None:
    headers = _group_client(client)

    # Автосинхронизация применяется, пока пояс не ручной.
    response = client.patch(
        "/notifications/settings",
        json={"auto_timezone_offset_minutes": 120},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["timezone_offset_minutes"] == 120
    assert response.json()["timezone_is_manual"] is False

    # Пользователь задал пояс вручную — авто больше не перетирает его.
    client.patch(
        "/notifications/settings",
        json={"timezone_offset_minutes": 300},
        headers=headers,
    )
    response = client.patch(
        "/notifications/settings",
        json={"auto_timezone_offset_minutes": 60},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["timezone_offset_minutes"] == 300
    assert response.json()["timezone_is_manual"] is True


def test_due_mark_sent_then_silence(
    client: TestClient, monkeypatch
) -> None:
    headers = _group_client(client)
    _create_homework(client, headers, TRIGGER.replace(day=11))
    client.patch(
        "/notifications/settings",
        json={"notify_time": "19:00", "days_before": [1], "include_overdue": True},
        headers=headers,
    )
    monkeypatch.setattr(notifications_router, "_utc_now", lambda: NOW_UTC)

    due = client.get("/notifications/due")
    assert due.status_code == 200, due.text
    summaries = due.json()
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["local_date"] == TRIGGER.isoformat()
    assert summary["timezone_offset_minutes"] == 180
    assert summary["overdue"] == []
    assert [bucket["days_before"] for bucket in summary["upcoming"]] == [1]
    assert summary["upcoming"][0]["target_date"] == "2026-01-11"
    assert summary["upcoming"][0]["items"][0]["subject"] == "Математика"

    marked = client.post(
        "/notifications/mark-sent",
        json={
            "user_id": summary["user_id"],
            "local_date": summary["local_date"],
        },
    )
    assert marked.status_code == 204, marked.text

    # Повторный опрос в том же окне — пусто (защита от дублей).
    assert client.get("/notifications/due").json() == []


def test_due_respects_internal_secret(
    client: TestClient, monkeypatch
) -> None:
    _group_client(client)
    monkeypatch.setenv("INTERNAL_API_SECRET", "top-secret")
    get_settings.cache_clear()

    assert client.get("/notifications/due").status_code == 403
    assert (
        client.get(
            "/notifications/due", headers={"X-Internal-Secret": "wrong"}
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/notifications/due", headers={"X-Internal-Secret": "top-secret"}
        ).status_code
        == 200
    )
    # mark-sent защищён тем же заголовком.
    assert (
        client.post(
            "/notifications/mark-sent",
            json={"user_id": 1, "local_date": TRIGGER.isoformat()},
        ).status_code
        == 403
    )


def test_settings_require_authentication(client: TestClient) -> None:
    assert client.get("/notifications/settings").status_code == 401
