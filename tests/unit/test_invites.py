"""Ссылки-приглашения: Telegram ведёт в бота, VK — в сообщество с ботом."""

from __future__ import annotations

from backend.app.config import get_settings
from backend.app.invites import build_invite_link, build_vk_invite_link


def test_build_invite_link_keeps_telegram_deeplink():
    assert (
        build_invite_link("ABC123", bot_username="@miracle_bot")
        == "https://t.me/miracle_bot?start=join_ABC123"
    )


def test_build_vk_invite_link_uses_group_id_not_mini_app():
    assert (
        build_vk_invite_link("ABC123", group_id=555)
        == "https://vk.com/write-555?ref=join_ABC123"
    )


def test_build_vk_invite_link_requires_group_id_and_code(monkeypatch):
    monkeypatch.setenv("VK_GROUP_ID", "")
    get_settings.cache_clear()
    try:
        assert build_vk_invite_link("ABC123") == ""
        assert build_vk_invite_link("", group_id=555) == ""
    finally:
        get_settings.cache_clear()
