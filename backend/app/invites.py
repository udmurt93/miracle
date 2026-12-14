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


def build_vk_invite_link(invite_code: str, group_id: int | None = None) -> str:
    """Ссылка приглашения в VK-бота: `vk.com/write-<id>?ref=join_<code>`.

    Ведёт в диалог с сообществом (ботом), а не в Mini App. `ref` вернётся
    в объекте первого сообщения (`message_new`), и бот вступит в группу
    автоматически. Пустой ID сообщества или код — пустая строка.
    """
    code = (invite_code or "").strip()
    community_id = group_id or get_settings().vk_group_id
    if not community_id or not code:
        return ""
    return f"https://vk.com/write-{community_id}?ref=join_{code}"
