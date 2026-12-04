"""Middleware бота: лёгкая синхронизация профиля пользователя с бэкендом.

Имя и @username из Telegram нужны Mini App и списку участников, но
`/users/register` вызывается только на `/start`. Поэтому каждый апдейт
проходит через этот middleware: профиль сравнивается с in-memory кэшем и
уходит в `PATCH /users/me` только при первом появлении в процессе или
изменении. Ошибка синхронизации логируется и НИКОГДА не ломает обработку
апдейта — это фоновая косметика, а не часть сценария.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot import api_client

logger = logging.getLogger("miracle.bot.profile_sync")


class ProfileSyncMiddleware(BaseMiddleware):
    """Сравнить профиль `event.from_user` с кэшем и обновить при изменении."""

    def __init__(self) -> None:
        self._cache: dict[int, tuple[str | None, str | None]] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is not None:
            await self.sync_profile(user)
        return await handler(event, data)

    async def sync_profile(self, user: Any) -> None:
        """Отправить профиль на бэкенд, если он новый или изменился."""
        profile = (user.first_name, user.username)
        if self._cache.get(user.id) == profile:
            return
        try:
            await api_client.update_profile(
                user.id,
                first_name=user.first_name,
                username=user.username,
            )
        except Exception as error:  # noqa: BLE001 — апдейт не должен падать
            logger.warning(
                "Profile sync failed for user %s: %s", user.id, error
            )
            return
        self._cache[user.id] = profile

    def forget(self, user_id: int | None = None) -> None:
        """Сбросить кэш (для тестов и ручной инвалидации)."""
        if user_id is None:
            self._cache.clear()
        else:
            self._cache.pop(user_id, None)


__all__ = ["ProfileSyncMiddleware"]
