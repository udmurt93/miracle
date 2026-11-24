"""Тесты проверки initData и Bearer-токенов (backend/app/auth.py)."""

from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException

from backend.app.auth import (
    AuthError,
    create_access_token,
    get_optional_bearer_user_id,
    get_token_secret,
    resolve_telegram_user_id,
    verify_access_token,
    verify_telegram_init_data,
)

BOT_TOKEN = "123456:TEST-TOKEN"
NOW = 1_800_000_000


def _sign(fields: dict[str, str], bot_token: str = BOT_TOKEN) -> str:
    """Независимая от прод-кода реализация подписи Telegram initData."""
    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode(), hashlib.sha256
    ).digest()
    return hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()


def _init_data(
    *,
    user_id: int = 777,
    auth_date: int = NOW,
    bot_token: str = BOT_TOKEN,
    user: dict | None = None,
    extra: dict | None = None,
) -> str:
    fields = {
        "auth_date": str(auth_date),
        "query_id": "AAE",
        "user": json.dumps(
            user if user is not None else {"id": user_id, "first_name": "Иван"},
            ensure_ascii=False,
        ),
    }
    fields.update(extra or {})
    fields["hash"] = _sign(fields, bot_token)
    return urlencode(fields)


def test_valid_init_data_returns_user() -> None:
    init_data = _init_data(
        user_id=42,
        user={"id": 42, "first_name": "Иван", "username": "ivan"},
    )

    result = verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)

    assert result == {
        "telegram_user_id": 42,
        "username": "ivan",
        "first_name": "Иван",
    }


def test_tampered_init_data_is_rejected() -> None:
    init_data = _init_data()
    tampered = init_data.replace("777", "778")
    assert tampered != init_data

    with pytest.raises(AuthError):
        verify_telegram_init_data(tampered, BOT_TOKEN, now=NOW)


def test_missing_hash_is_rejected() -> None:
    init_data = urlencode({"auth_date": str(NOW), "user": '{"id": 1}'})

    with pytest.raises(AuthError):
        verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)


def test_expired_auth_date_is_rejected() -> None:
    init_data = _init_data(auth_date=NOW - 86401)

    with pytest.raises(AuthError):
        verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)


def test_future_auth_date_beyond_tolerance_is_rejected() -> None:
    init_data = _init_data(auth_date=NOW + 301)

    with pytest.raises(AuthError):
        verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)


def test_small_future_skew_is_allowed() -> None:
    init_data = _init_data(auth_date=NOW + 300)

    result = verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)

    assert result["telegram_user_id"] == 777


def test_invalid_user_json_is_rejected() -> None:
    fields = {"auth_date": str(NOW), "user": "not-a-json"}
    fields["hash"] = _sign(fields)
    init_data = urlencode(fields)

    with pytest.raises(AuthError):
        verify_telegram_init_data(init_data, BOT_TOKEN, now=NOW)


def test_empty_bot_token_is_auth_error() -> None:
    with pytest.raises(AuthError):
        verify_telegram_init_data(_init_data(), "", now=NOW)


def test_access_token_roundtrip() -> None:
    token = create_access_token(777, "secret", ttl_seconds=3600, now=NOW)

    assert verify_access_token(token, "secret", now=NOW + 10) == 777


def test_access_token_with_wrong_secret_is_rejected() -> None:
    token = create_access_token(777, "secret", now=NOW)

    with pytest.raises(AuthError):
        verify_access_token(token, "other-secret", now=NOW)


def test_expired_access_token_is_rejected() -> None:
    token = create_access_token(777, "secret", ttl_seconds=60, now=NOW)

    with pytest.raises(AuthError):
        verify_access_token(token, "secret", now=NOW + 60)


def test_tampered_access_token_is_rejected() -> None:
    token = create_access_token(777, "secret", now=NOW)
    tampered = token[:-1] + ("a" if token[-1] != "a" else "b")

    with pytest.raises(AuthError):
        verify_access_token(tampered, "secret", now=NOW)


def test_token_secret_prefers_explicit_setting() -> None:
    settings = SimpleNamespace(auth_secret="explicit", telegram_bot_token=BOT_TOKEN)

    assert get_token_secret(settings) == "explicit"


def test_token_secret_falls_back_to_bot_token_hash() -> None:
    settings = SimpleNamespace(auth_secret=None, telegram_bot_token=BOT_TOKEN)

    assert get_token_secret(settings) == hashlib.sha256(
        BOT_TOKEN.encode()
    ).hexdigest()


def test_token_secret_requires_any_configuration() -> None:
    settings = SimpleNamespace(auth_secret=None, telegram_bot_token="")

    with pytest.raises(AuthError):
        get_token_secret(settings)


def test_resolve_accepts_bearer_without_explicit_id() -> None:
    assert resolve_telegram_user_id(None, 777) == 777


def test_resolve_accepts_matching_ids() -> None:
    assert resolve_telegram_user_id(777, 777) == 777


def test_resolve_rejects_mismatched_ids() -> None:
    with pytest.raises(HTTPException) as exc_info:
        resolve_telegram_user_id(777, 778)

    assert exc_info.value.status_code == 403


def test_resolve_keeps_legacy_explicit_id() -> None:
    assert resolve_telegram_user_id(777, None) == 777


def test_resolve_requires_authentication() -> None:
    with pytest.raises(HTTPException) as exc_info:
        resolve_telegram_user_id(None, None)

    assert exc_info.value.status_code == 401


def test_bearer_dependency_without_header_returns_none() -> None:
    assert get_optional_bearer_user_id(None) is None


def test_bearer_dependency_rejects_malformed_header() -> None:
    with pytest.raises(HTTPException) as exc_info:
        get_optional_bearer_user_id("Basic abc")

    assert exc_info.value.status_code == 401
