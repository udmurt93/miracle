"""Синхронизация профиля VK-пользователя с бэкендом.

`users.get` вызывается один раз на пользователя за процесс: имя и screen_name
кэшируются. В `PATCH /users/me` профиль уходит только при первом появлении или
изменении. Если профиля ещё нет в БД (404), это не ошибка — пользователь
зарегистрируется на `/start`, а синк повторится на следующем апдейте.
"""

from __future__ import annotations

import logging

from bot import api_client
from bot.api_client import ApiError
from vk_bot.vk_api import VkApi

logger = logging.getLogger("miracle.vk_bot.profile")


class ProfileSync:
    """Кэш профилей VK и ленивый PATCH /users/me."""

    def __init__(self, api: VkApi) -> None:
        self.api = api
        self._profiles: dict[int, dict] = {}
        self._synced: dict[int, tuple[str | None, str | None]] = {}

    async def fetch(self, user_id: int) -> dict | None:
        """Профиль из кэша или `users.get` (с fields=screen_name)."""
        cached = self._profiles.get(user_id)
        if cached is not None:
            return cached
        try:
            profile = await self.api.get_user(user_id)
        except Exception as error:  # noqa: BLE001 — косметика, не часть сценария
            logger.warning("Cannot fetch VK user %s: %s", user_id, error)
            return None
        if profile is None:
            return None
        self._profiles[user_id] = profile
        return profile

    async def _patch(self, user_id: int, profile: dict) -> None:
        first_name = profile.get("first_name")
        screen_name = profile.get("screen_name")
        current = (first_name, screen_name)
        if self._synced.get(user_id) == current:
            return
        try:
            await api_client.update_profile(
                user_id,
                first_name=first_name,
                username=screen_name,
                platform="vk",
            )
        except ApiError as error:
            if error.status_code == 404:
                # Профиля ещё нет — зарегистрируется на /start.
                logger.info("VK profile %s is not registered yet", user_id)
                return
            logger.warning("VK profile sync failed for %s: %s", user_id, error)
            return
        except Exception as error:  # noqa: BLE001 — апдейт не должен падать
            logger.warning("VK profile sync failed for %s: %s", user_id, error)
            return
        self._synced[user_id] = current

    async def sync(self, user_id: int, profile: dict | None = None) -> None:
        """Обновить имя/username, если профиль новый или изменился."""
        info = profile if profile is not None else await self.fetch(user_id)
        if info is not None:
            await self._patch(user_id, info)

    @staticmethod
    def full_name_from(profile: dict | None) -> str | None:
        """«Имя Фамилия» из профиля VK; None, если данных нет."""
        if profile is None:
            return None
        parts = [
            str(profile.get("first_name") or "").strip(),
            str(profile.get("last_name") or "").strip(),
        ]
        return " ".join(part for part in parts if part) or None

    async def full_name(self, user_id: int) -> str | None:
        """Полное имя пользователя из кэша/`users.get` (для join/create)."""
        return self.full_name_from(await self.fetch(user_id))

    def cached_full_name(self, user_id: int) -> str | None:
        """Полное имя только из кэша, без обращения к VK."""
        return self.full_name_from(self._profiles.get(user_id))

    async def register(self, user_id: int) -> dict | None:
        """Идемпотентная регистрация на /start с полным именем из VK."""
        info = await self.fetch(user_id)
        full_name = self.full_name_from(info)
        try:
            await api_client.register_user(
                user_id,
                full_name,
                platform="vk",
            )
        except Exception as error:  # noqa: BLE001 — хендлер сам покажет ошибку
            logger.warning("VK registration failed for %s: %s", user_id, error)
            return info
        await self.sync(user_id, info)
        return info

    def forget(self, user_id: int | None = None) -> None:
        """Сбросить кэш (тесты/ручная инвалидация)."""
        if user_id is None:
            self._profiles.clear()
            self._synced.clear()
            return
        self._profiles.pop(user_id, None)
        self._synced.pop(user_id, None)


__all__ = ["ProfileSync"]
