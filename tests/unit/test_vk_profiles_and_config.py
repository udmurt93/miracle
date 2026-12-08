"""Юнит-тесты настроек и синхронизации профиля VK-бота (Шаг 27.3)."""

from __future__ import annotations

import pytest

from bot import api_client
from bot.config import Settings
from vk_bot import config as vk_config
from vk_bot.profiles import ProfileSync


def test_empty_int_env_values_mean_not_configured():
    settings = Settings(vk_group_id="", vk_app_id="")
    assert settings.vk_group_id is None
    assert settings.vk_app_id is None


def test_disabled_reason_requires_token_and_group():
    base = vk_config.VkConfig(
        token="t", group_id=1, api_version="5.199", app_id=None, backend_url=""
    )
    assert vk_config.disabled_reason(base) is None
    assert "VK_BOT_TOKEN" in vk_config.disabled_reason(
        vk_config.VkConfig(
            token="", group_id=1, api_version="5.199", app_id=None, backend_url=""
        )
    )
    assert "VK_GROUP_ID" in vk_config.disabled_reason(
        vk_config.VkConfig(
            token="t", group_id=None, api_version="5.199", app_id=None, backend_url=""
        )
    )


def test_load_vk_config_reads_shared_settings(monkeypatch):
    monkeypatch.setattr(vk_config.settings, "vk_bot_token", " token ")
    monkeypatch.setattr(vk_config.settings, "vk_group_id", 555)
    monkeypatch.setattr(vk_config.settings, "vk_bot_api_version", "")
    monkeypatch.setattr(vk_config.settings, "vk_app_id", 777)
    monkeypatch.setattr(vk_config.settings, "backend_url", "http://api")

    config = vk_config.load_vk_config()

    assert config.token == "token"
    assert config.group_id == 555
    assert config.api_version == vk_config.DEFAULT_API_VERSION
    assert config.app_id == 777
    assert config.backend_url == "http://api"


class FakeVkUsers:
    def __init__(self) -> None:
        self.calls = 0

    async def get_user(self, user_id: int) -> dict:
        self.calls += 1
        return {
            "id": user_id,
            "first_name": "Ваня",
            "last_name": "Вконтактов",
            "screen_name": "vanya",
        }


@pytest.mark.anyio
async def test_sync_patches_profile_once_per_change(monkeypatch):
    api = FakeVkUsers()
    sync = ProfileSync(api)
    patches: list[dict] = []

    async def fake_update_profile(user_id, *, first_name=None, username=None, platform="telegram"):
        patches.append(
            {
                "user_id": user_id,
                "first_name": first_name,
                "username": username,
                "platform": platform,
            }
        )
        return {}

    monkeypatch.setattr(api_client, "update_profile", fake_update_profile)

    await sync.sync(7)
    await sync.sync(7)

    assert api.calls == 1
    assert patches == [
        {
            "user_id": 7,
            "first_name": "Ваня",
            "username": "vanya",
            "platform": "vk",
        }
    ]


@pytest.mark.anyio
async def test_sync_ignores_unregistered_profile_and_retries(monkeypatch):
    api = FakeVkUsers()
    sync = ProfileSync(api)
    responses = [api_client.ApiError(404, "user not found"), {}]

    async def fake_update_profile(*args, **kwargs):
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(api_client, "update_profile", fake_update_profile)

    await sync.sync(7)  # 404 не должен ронять обработку апдейта
    await sync.sync(7)  # после регистрации повторяем

    assert responses == []
    assert sync.cached_full_name(7) == "Ваня Вконтактов"


@pytest.mark.anyio
async def test_register_posts_full_name_then_syncs(monkeypatch):
    api = FakeVkUsers()
    sync = ProfileSync(api)
    registered: list[tuple] = []
    patches: list[tuple] = []

    async def fake_register(user_id, full_name=None, *, platform="telegram"):
        registered.append((user_id, full_name, platform))
        return {}

    async def fake_update_profile(user_id, **kwargs):
        patches.append((user_id, kwargs))
        return {}

    monkeypatch.setattr(api_client, "register_user", fake_register)
    monkeypatch.setattr(api_client, "update_profile", fake_update_profile)

    profile = await sync.register(7)

    assert profile["first_name"] == "Ваня"
    assert registered == [(7, "Ваня Вконтактов", "vk")]
    assert patches[0][0] == 7
    assert patches[0][1]["platform"] == "vk"
