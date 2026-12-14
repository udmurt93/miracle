"""Юнит-тесты VK Groups Long Poll (Шаг 27.3).

VK-клиент подменяется заглушкой: проверяются запросы сервера, обработка
`failed` 1/2/3 и разбор `message_new` / `message_event` без сети.
"""

from __future__ import annotations

import json

import httpx
import pytest

from vk_bot.longpoll import LongPoll, LongPollState, parse_payload
from vk_bot.vk_api import VkApiError


class StubApi:
    """Минимальный VkApi: записывает вызовы и отдаёт заданные ответы."""

    def __init__(self, server=None, poll=None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.gets: list[tuple[str, dict]] = []
        self._server = server or {"key": "k", "server": "https://lp.vk.test", "ts": "1"}
        self._poll = poll or {}

    async def call(self, method: str, **params):
        self.calls.append((method, params))
        return self._server

    async def http_get(self, url: str, *, params: dict | None = None) -> dict:
        self.gets.append((url, dict(params or {})))
        return self._poll


@pytest.mark.anyio
async def test_fetch_state_calls_groups_longpoll_server():
    api = StubApi()
    longpoll = LongPoll(api, 555)
    state = await longpoll.fetch_state()

    assert state == LongPollState(key="k", server="https://lp.vk.test", ts="1")
    assert api.calls == [("groups.getLongPollServer", {"group_id": 555})]


@pytest.mark.anyio
async def test_poll_passes_act_key_ts_and_wait():
    api = StubApi()
    longpoll = LongPoll(api, 555, wait=25)
    await longpoll.poll(LongPollState(key="k", server="https://lp.vk.test", ts="9"))

    assert api.gets == [
        (
            "https://lp.vk.test",
            {"act": "a", "key": "k", "ts": "9", "wait": 25},
        )
    ]


@pytest.mark.anyio
async def test_step_handles_updates_and_moves_ts():
    messages: list = []

    async def on_message(message):
        messages.append(message)

    api = StubApi(
        poll={
            "ts": "10",
            "updates": [
                {
                    "type": "message_new",
                    "object": {
                        "message": {
                            "id": 5,
                            "from_id": 7,
                            "peer_id": 7,
                            "text": "/start",
                            "payload": json.dumps({"command": "start"}),
                            "ref": "join_ABC123",
                        }
                    },
                }
            ],
        }
    )
    longpoll = LongPoll(api, 555, on_message=on_message)
    state = await longpoll.step(
        LongPollState(key="k", server="https://lp.vk.test", ts="9")
    )

    assert state.ts == "10"
    assert len(messages) == 1
    assert messages[0].user_id == 7
    assert messages[0].text == "/start"
    assert messages[0].payload == {"command": "start"}
    assert messages[0].ref == "join_ABC123"
    assert messages[0].message_id == 5


@pytest.mark.anyio
async def test_step_failed_1_keeps_server_and_new_ts():
    api = StubApi(poll={"failed": 1, "ts": "11"})
    longpoll = LongPoll(api, 555)
    state = await longpoll.step(
        LongPollState(key="k", server="https://lp.vk.test", ts="9")
    )

    assert state.ts == "11"
    assert api.calls == []
    assert len(api.gets) == 1


@pytest.mark.parametrize("failed", [2, 3])
@pytest.mark.anyio
async def test_step_failed_2_and_3_refetch_server(failed):
    api = StubApi(
        server={"key": "new-key", "server": "https://lp2.vk.test", "ts": "20"},
        poll={"failed": failed},
    )
    longpoll = LongPoll(api, 555)
    state = await longpoll.step(
        LongPollState(key="k", server="https://lp.vk.test", ts="9")
    )

    assert state == LongPollState(
        key="new-key", server="https://lp2.vk.test", ts="20"
    )
    assert api.calls == [("groups.getLongPollServer", {"group_id": 555})]


@pytest.mark.anyio
async def test_message_event_is_dispatched_to_callback():
    callbacks: list = []

    async def on_callback(callback):
        callbacks.append(callback)

    api = StubApi(
        poll={
            "ts": "12",
            "updates": [
                {
                    "type": "message_event",
                    "object": {
                        "user_id": 7,
                        "peer_id": 7,
                        "event_id": "ev-1",
                        "conversation_message_id": 33,
                        "payload": {"command": "group:qr"},
                    },
                }
            ],
        }
    )
    longpoll = LongPoll(api, 555, on_callback=on_callback)
    await longpoll.step(
        LongPollState(key="k", server="https://lp.vk.test", ts="9")
    )

    assert len(callbacks) == 1
    callback = callbacks[0]
    assert callback.event_id == "ev-1"
    assert callback.payload == {"command": "group:qr"}
    assert callback.conversation_message_id == 33


@pytest.mark.anyio
async def test_run_stops_after_max_steps():
    api = StubApi(poll={"ts": "1", "updates": []})
    longpoll = LongPoll(api, 555)
    await longpoll.run(max_steps=2)

    assert len(api.gets) == 2


@pytest.mark.anyio
async def test_run_reconnects_after_network_error():
    """Обрыв сети — не повод падать: ждём паузу и повторяем запрос."""

    class FlakyApi(StubApi):
        def __init__(self) -> None:
            super().__init__(poll={"ts": "1", "updates": []})
            self.attempts = 0

        async def http_get(self, url: str, *, params: dict | None = None) -> dict:
            self.attempts += 1
            if self.attempts == 1:
                raise httpx.ConnectError("connection reset")
            return await super().http_get(url, params=params)

    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    api = FlakyApi()
    longpoll = LongPoll(api, 555, reconnect_delay=2.0, sleep=fake_sleep)
    await longpoll.run(max_steps=1)

    assert sleeps == [2.0]
    assert api.attempts == 2
    # После сбоя состояние перезапрашивается, а не переиспользуется.
    assert api.calls == [
        ("groups.getLongPollServer", {"group_id": 555}),
        ("groups.getLongPollServer", {"group_id": 555}),
    ]


@pytest.mark.anyio
async def test_run_does_not_retry_vk_api_errors():
    """Ошибка API (токен/права) пробрасывается, чтобы контейнер перезапустился."""

    class BrokenApi(StubApi):
        async def call(self, method: str, **params):
            raise VkApiError(5, "User authorization failed")

    longpoll = LongPoll(BrokenApi(), 555)
    with pytest.raises(VkApiError):
        await longpoll.run(max_steps=1)


def test_parse_payload_accepts_dict_string_and_garbage():
    assert parse_payload({"command": "start"}) == {"command": "start"}
    assert parse_payload('{"command":"start"}') == {"command": "start"}
    assert parse_payload("not-json") == {}
    assert parse_payload("") == {}
    assert parse_payload(None) == {}
    assert parse_payload("[1,2]") == {}
