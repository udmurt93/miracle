"""Настройки VK-бота.

Значения читаются из общего `bot.config.Settings` (одна `.env` на контейнер),
но собраны в отдельный неизменяемый объект: точки входа и тесты не зависят от
того, какие ещё поля есть у Telegram-бота.
"""

from __future__ import annotations

from dataclasses import dataclass

from bot.config import settings

# Версия VK API по умолчанию. Явная фиксация защищает от неожиданной смены
# формата событий на стороне ВК.
DEFAULT_API_VERSION = "5.199"


@dataclass(frozen=True)
class VkConfig:
    """Всё, что нужно VK-боту для запуска."""

    token: str
    group_id: int | None
    api_version: str
    app_id: int | None
    backend_url: str


def load_vk_config() -> VkConfig:
    """Собрать настройки VK-бота из общего окружения."""
    return VkConfig(
        token=(settings.vk_bot_token or "").strip(),
        group_id=settings.vk_group_id,
        api_version=(settings.vk_bot_api_version or DEFAULT_API_VERSION).strip()
        or DEFAULT_API_VERSION,
        app_id=settings.vk_app_id,
        backend_url=settings.backend_url,
    )


def disabled_reason(config: VkConfig) -> str | None:
    """Почему VK-бот не может запуститься, или None."""
    if not config.token:
        return "VK_BOT_TOKEN is empty"
    if config.group_id is None:
        return "VK_GROUP_ID is empty"
    return None


__all__ = [
    "DEFAULT_API_VERSION",
    "VkConfig",
    "disabled_reason",
    "load_vk_config",
]
