"""Тесты нормализации DATABASE_URL под Railway (Шаг 26.1)."""

from __future__ import annotations

import pytest

from backend.app.config import Settings, normalize_database_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Railway отдаёт именно такие строки.
        (
            "postgres://user:pass@host:5432/db",
            "postgresql+psycopg://user:pass@host:5432/db",
        ),
        (
            "postgresql://user:pass@host:5432/db",
            "postgresql+psycopg://user:pass@host:5432/db",
        ),
        # Уже нормализованный URL не трогаем.
        (
            "postgresql+psycopg://user:pass@host:5432/db",
            "postgresql+psycopg://user:pass@host:5432/db",
        ),
        # SQLite (тесты и локальная разработка) не трогаем.
        ("sqlite://", "sqlite://"),
        ("sqlite:///tmp/test.db", "sqlite:///tmp/test.db"),
        ("", ""),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_normalize_database_url_is_idempotent() -> None:
    once = normalize_database_url("postgres://u:p@h/db")
    assert normalize_database_url(once) == once


def test_settings_normalizes_railway_database_url(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@railway/db")
    settings = Settings()
    assert settings.database_url == "postgresql+psycopg://u:p@railway/db"


def test_storage_backend_defaults_to_local(monkeypatch) -> None:
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    settings = Settings()
    assert settings.storage_backend == "local"
    assert settings.s3_region == "auto"
    assert settings.s3_prefix == "attachments"


def test_storage_backend_rejects_unknown_value(monkeypatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "ftp")
    with pytest.raises(ValueError):
        Settings()


def test_empty_vk_app_id_in_env_is_none(monkeypatch) -> None:
    """`VK_APP_ID=` в .env — «не задан», а не ошибка разбора int."""
    monkeypatch.setenv("VK_APP_ID", "")
    assert Settings().vk_app_id is None
