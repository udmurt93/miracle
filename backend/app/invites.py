"""Сборка deep-link приглашения в группу.

Формат `?start=join_<code>` — новый контракт: префикс `join_` отделяет код от
других возможных start-параметров. Бот понимает и старый формат без префикса.
"""

from __future__ import annotations

from backend.app.config import get_settings


def build_invite_link(invite_code: str, bot_username: str | None = None) -> str:
    """Вернуть https://t.me/<bot>?start=join_<code>."""
    username = (bot_username or get_settings().telegram_bot_username).lstrip("@")
    return f"https://t.me/{username}?start=join_{invite_code}"
