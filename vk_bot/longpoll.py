"""Groups Long Poll: получение событий сообщества и их диспатч.

VK отдаёт события через `groups.getLongPollServer` и обычный GET к выданному
`server` с `act=a`. Разбираем только два типа, нужных боту:
`message_new` (сообщение) и `message_event` (нажатие callback-кнопки).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import httpx

from vk_bot.vk_api import VkApi

logger = logging.getLogger("miracle.vk_bot.longpoll")

# Сетевой сбой Long Poll — штатная ситуация: соединение живёт `wait` секунд и
# регулярно рвётся. Переподключаемся с нарастающей паузой, не роняя процесс.
RECONNECT_DELAY = 5.0
MAX_RECONNECT_DELAY = 60.0


def parse_payload(raw: object) -> dict:
    """Payload кнопки/команды: VK присылает JSON-строку, иногда dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


@dataclass
class LongPollState:
    """Текущая точка Long Poll: ключ, сервер и `ts`."""

    key: str
    server: str
    ts: str


@dataclass
class VkMessage:
    """Нормализованное сообщение `message_new`."""

    user_id: int
    peer_id: int
    text: str
    payload: dict = field(default_factory=dict)
    # `ref` из ссылки vk.me/...?ref=... — возвращается VK в первом сообщении.
    ref: str = ""
    message_id: int | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class VkCallback:
    """Нормализованное нажатие inline-кнопки `message_event`."""

    user_id: int
    peer_id: int
    event_id: str
    payload: dict = field(default_factory=dict)
    conversation_message_id: int | None = None
    raw: dict = field(default_factory=dict)


MessageHandler = Callable[[VkMessage], Awaitable[None]]
CallbackHandler = Callable[[VkCallback], Awaitable[None]]


class LongPoll:
    """Цикл Long Poll с обработкой `failed: 1/2/3`."""

    def __init__(
        self,
        api: VkApi,
        group_id: int,
        *,
        on_message: MessageHandler | None = None,
        on_callback: CallbackHandler | None = None,
        wait: int = 25,
        reconnect_delay: float = RECONNECT_DELAY,
        sleep=asyncio.sleep,
    ) -> None:
        self.api = api
        self.group_id = group_id
        self.on_message = on_message
        self.on_callback = on_callback
        self.wait = wait
        self.reconnect_delay = reconnect_delay
        self._sleep = sleep

    async def fetch_state(self) -> LongPollState:
        """Запросить сервер/ключ/ts у `groups.getLongPollServer`."""
        response = await self.api.call(
            "groups.getLongPollServer",
            group_id=self.group_id,
        )
        return LongPollState(
            key=str(response["key"]),
            server=str(response["server"]),
            ts=str(response["ts"]),
        )

    async def poll(self, state: LongPollState) -> dict:
        """Один GET к серверу Long Poll (может висеть до `wait` секунд)."""
        return await self.api.http_get(
            state.server,
            params={
                "act": "a",
                "key": state.key,
                "ts": state.ts,
                "wait": self.wait,
            },
        )

    async def process_updates(self, updates: list) -> None:
        """Разобрать и передать события обработчикам."""
        for update in updates or []:
            if not isinstance(update, dict):
                continue
            event_type = update.get("type")
            if event_type == "message_new":
                await self._handle_message(update.get("object") or {})
            elif event_type == "message_event":
                await self._handle_callback(update.get("object") or {})

    async def _handle_message(self, obj: dict) -> None:
        message = obj.get("message") or {}
        if not message:
            return
        user_id = int(message.get("from_id") or 0)
        peer_id = int(message.get("peer_id") or user_id)
        event = VkMessage(
            user_id=user_id,
            peer_id=peer_id,
            text=str(message.get("text") or ""),
            payload=parse_payload(message.get("payload")),
            ref=str(message.get("ref") or ""),
            message_id=message.get("id"),
            raw=message,
        )
        if self.on_message is not None:
            await self.on_message(event)

    async def _handle_callback(self, obj: dict) -> None:
        peer_id = int(obj.get("peer_id") or 0)
        event = VkCallback(
            user_id=int(obj.get("user_id") or 0),
            peer_id=peer_id,
            event_id=str(obj.get("event_id") or ""),
            payload=parse_payload(obj.get("payload")),
            conversation_message_id=obj.get("conversation_message_id"),
            raw=obj,
        )
        if self.on_callback is not None:
            await self.on_callback(event)

    async def step(self, state: LongPollState) -> LongPollState:
        """Один шаг: обновить `ts`, перезапросить сервер при `failed`."""
        response = await self.poll(state)
        failed = response.get("failed")
        if failed == 1:
            # Устаревший ts: VK отдал новый — продолжаем с ним.
            if response.get("ts") is not None:
                state.ts = str(response["ts"])
            logger.info("Long Poll failed=1: ts updated")
            return state
        if failed in (2, 3):
            # Ключ/сервер устарели — запрашиваем всё заново.
            logger.info("Long Poll failed=%s: refetching server", failed)
            return await self.fetch_state()
        if failed is not None:
            logger.warning("Long Poll returned unknown failed=%s", failed)
            return await self.fetch_state()

        if response.get("ts") is not None:
            state.ts = str(response["ts"])
        await self.process_updates(list(response.get("updates") or []))
        return state

    async def _wait(self, stop: asyncio.Event | None, delay: float) -> None:
        """Пауза перед переподключением, прерываемая остановкой процесса."""
        if stop is None:
            await self._sleep(delay)
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass

    async def run(
        self,
        stop: asyncio.Event | None = None,
        *,
        max_steps: int | None = None,
    ) -> None:
        """Бесконечный цикл опроса; `max_steps` нужен только тестам.

        Сетевые ошибки (таймаут, обрыв соединения) не завершают процесс:
        переподключаемся после паузы и заново берём `server`/`key`/`ts`.
        Ошибки VK API (`VkApiError`) по-прежнему пробрасываются — это, как
        правило, неверный токен или права, и падать нужно сразу.
        """
        state: LongPollState | None = None
        steps = 0
        delay = self.reconnect_delay
        while stop is None or not stop.is_set():
            if max_steps is not None and steps >= max_steps:
                return
            try:
                if state is None:
                    state = await self.fetch_state()
                state = await self.step(state)
            except httpx.HTTPError as error:
                logger.warning(
                    "Long Poll network error: %s; reconnecting in %.0f s",
                    error,
                    delay,
                )
                state = None
                await self._wait(stop, delay)
                delay = min(delay * 2, MAX_RECONNECT_DELAY)
                continue
            delay = self.reconnect_delay
            steps += 1


__all__ = [
    "LongPoll",
    "LongPollState",
    "VkCallback",
    "VkMessage",
    "parse_payload",
]
