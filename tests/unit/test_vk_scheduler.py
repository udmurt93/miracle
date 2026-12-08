"""Юнит-тесты планировщика VK-сводок (Шаг 27.4)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from vk_bot import scheduler
from vk_bot.vk_api import VkApiError


class FakeApi:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.sent: list[dict] = []

    async def send_message(self, peer_id, text, keyboard=None, attachment=None):
        if self.error is not None:
            raise self.error
        self.sent.append({"peer_id": peer_id, "text": text, "keyboard": keyboard})
        return len(self.sent)


class FakeApiClient:
    def __init__(self, due: list[dict]) -> None:
        self.due = due
        self.platforms: list[str | None] = []
        self.marked: list[tuple[int, str]] = []

    async def get_due_notifications(self, platform=None):
        self.platforms.append(platform)
        return list(self.due)

    async def mark_notification_sent(self, user_id, local_date):
        self.marked.append((user_id, local_date))
        return True


def due_payload() -> dict:
    return {
        "user_id": 10,
        "vk_user_id": 910,
        "local_date": "2026-12-08",
        "overdue": [],
        "upcoming": [
            {
                "days_before": 1,
                "target_date": "2026-12-09",
                "items": [
                    {
                        "id": 1,
                        "subject": "Математика",
                        "description": "Решить №5",
                        "deadline": "2026-12-09",
                        "is_personal": False,
                        "attachments_count": 0,
                    }
                ],
            }
        ],
    }


@pytest.mark.anyio
async def test_scheduler_requests_vk_platform_and_marks_sent():
    api = FakeApi()
    client = FakeApiClient([due_payload()])

    sent = await scheduler.process_due_notifications_once(api, client)

    assert sent == 1
    assert client.platforms == ["vk"]
    assert client.marked == [(10, "2026-12-08")]
    assert api.sent[0]["peer_id"] == 910
    assert "Математика" in api.sent[0]["text"]
    assert "На завтра" in api.sent[0]["text"]
    assert api.sent[0]["keyboard"] is not None


@pytest.mark.anyio
async def test_scheduler_marks_undeliverable_901_as_sent():
    api = FakeApi(VkApiError(901, "cannot send", method="messages.send"))
    client = FakeApiClient([due_payload()])

    sent = await scheduler.process_due_notifications_once(api, client)

    assert sent == 0
    assert client.marked == [(10, "2026-12-08")]
    assert api.sent == []


@pytest.mark.anyio
async def test_scheduler_keeps_network_error_for_retry():
    api = FakeApi(httpx.ConnectError("no network"))
    client = FakeApiClient([due_payload()])

    sent = await scheduler.process_due_notifications_once(api, client)

    assert sent == 0
    assert client.marked == []


@pytest.mark.anyio
async def test_scheduler_skips_due_without_vk_user_id():
    payload = due_payload()
    payload.pop("vk_user_id")
    api = FakeApi()
    client = FakeApiClient([payload])

    sent = await scheduler.process_due_notifications_once(api, client)

    assert sent == 0
    assert api.sent == []
    assert client.marked == []


@pytest.mark.anyio
async def test_scheduler_splits_long_digest_into_messages():
    payload = due_payload()
    payload["upcoming"][0]["items"] = [
        {
            "id": index,
            "subject": "Математика",
            "description": "Очень длинное описание " * 40,
            "deadline": "2026-12-09",
            "is_personal": False,
            "attachments_count": 0,
        }
        for index in range(60)
    ]
    api = FakeApi()
    client = FakeApiClient([payload])

    await scheduler.process_due_notifications_once(api, client)

    assert len(api.sent) > 1
    # Клавиатура только под последней частью, иначе она дублируется.
    assert api.sent[-1]["keyboard"] is not None
    assert all(item["keyboard"] is None for item in api.sent[:-1])


@pytest.mark.anyio
async def test_scheduler_stops_on_cancellation():
    api = FakeApi()
    client = FakeApiClient([due_payload()])

    async def sleep(_seconds):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await scheduler.run_notification_scheduler(
            api, client, interval_seconds=1, sleep=sleep
        )
    assert len(client.platforms) == 1
