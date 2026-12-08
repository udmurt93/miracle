"""Проверка подписи launch params VK и кросс-платформенной личности (Шаг 27.1)."""

from __future__ import annotations

import base64
import hashlib
import hmac
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException

from backend.app.auth import (
    PLATFORM_TELEGRAM,
    PLATFORM_VK,
    AuthError,
    AuthIdentity,
    UserIdentity,
    create_access_token,
    resolve_user_identity,
    verify_access_token_identity,
    verify_vk_launch_params,
)

APP_SECRET = "vk-test-secret"
APP_ID = 51234567
NOW = 1_800_000_000


def _sign(params: dict[str, str], secret: str = APP_SECRET) -> str:
    """Независимая от прод-кода реализация подписи VK launch params.

    VK (как и официальные примеры на PHP/Node/Python) подписывает
    URL-encoded строку отсортированных `vk_`-параметров: пустые значения
    остаются `key=`, запятые и кириллица percent-encoded.
    """
    vk_pairs = sorted(
        (key, value) for key, value in params.items() if key.startswith("vk_")
    )
    data_check_string = urlencode(vk_pairs)
    digest = hmac.new(
        secret.encode(), data_check_string.encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _launch_params(
    *,
    user_id: int = 555,
    app_id: int = APP_ID,
    secret: str = APP_SECRET,
    extra: dict[str, str] | None = None,
) -> str:
    params = {
        "vk_app_id": str(app_id),
        "vk_user_id": str(user_id),
        "vk_language": "ru",
        "vk_first_name": "Иван",
        "vk_last_name": "Петров",
    }
    params.update(extra or {})
    params["sign"] = _sign(params, secret)
    return urlencode(params)


def test_valid_launch_params_return_user() -> None:
    result = verify_vk_launch_params(_launch_params(), APP_SECRET, app_id=APP_ID)

    assert result == {
        "vk_user_id": 555,
        "app_id": APP_ID,
        "first_name": "Иван",
        "last_name": "Петров",
    }


def test_leading_question_mark_is_tolerated() -> None:
    result = verify_vk_launch_params(
        "?" + _launch_params(), APP_SECRET, app_id=APP_ID
    )

    assert result["vk_user_id"] == 555


def test_fake_sign_is_rejected() -> None:
    params = dict(
        pair.split("=", 1) for pair in _launch_params(secret="other-secret").split("&")
    )

    with pytest.raises(AuthError):
        verify_vk_launch_params(urlencode(params), APP_SECRET)


def test_tampered_param_is_rejected() -> None:
    raw = _launch_params()
    tampered = raw.replace("vk_user_id=555", "vk_user_id=556")
    assert tampered != raw

    with pytest.raises(AuthError):
        verify_vk_launch_params(tampered, APP_SECRET)


def test_non_vk_params_do_not_participate_in_signature() -> None:
    # VK подписывает только `vk_`-поля, поэтому добавленный клиентом параметр
    # без префикса не ломает проверку.
    raw = _launch_params() + "&custom_param=1&sign_extra=abc"

    result = verify_vk_launch_params(raw, APP_SECRET, app_id=APP_ID)

    assert result["vk_user_id"] == 555


def test_empty_vk_param_participates_in_signature() -> None:
    """Пустой `vk_access_token_settings=` входит в подпись как `key=`."""
    params = {
        "vk_app_id": str(APP_ID),
        "vk_user_id": "555",
        "vk_access_token_settings": "",
    }
    signed = dict(params)
    signed["sign"] = _sign(signed)

    result = verify_vk_launch_params(urlencode(signed), APP_SECRET, app_id=APP_ID)
    assert result["vk_user_id"] == 555

    # Подпись, посчитанная без пустого параметра, уже не подходит: значит,
    # он действительно участвует в расчёте, а не выбрасывается парсером.
    without_blank = {
        key: value
        for key, value in params.items()
        if key != "vk_access_token_settings"
    }
    without_blank["sign"] = _sign(without_blank)

    with pytest.raises(AuthError):
        verify_vk_launch_params(
            urlencode({**params, "sign": without_blank["sign"]}),
            APP_SECRET,
            app_id=APP_ID,
        )


def test_comma_separated_vk_param_is_signed_urlencoded() -> None:
    """Список прав подписывается в percent-encoded виде (`%2C`, не `,`)."""
    params = {
        "vk_app_id": str(APP_ID),
        "vk_user_id": "555",
        "vk_access_token_settings": "friends,notify",
    }
    params["sign"] = _sign(params)
    raw = urlencode(params)
    assert "vk_access_token_settings=friends%2Cnotify" in raw

    result = verify_vk_launch_params(raw, APP_SECRET, app_id=APP_ID)
    assert result["vk_user_id"] == 555

    # Подпись по сырой (декодированной) строке с `friends,notify` неверна.
    decoded_check = {
        key: value
        for key, value in params.items()
        if key.startswith("vk_")
    }
    data_check_string = "&".join(
        f"{key}={value}" for key, value in sorted(decoded_check.items())
    )
    decoded_digest = hmac.new(
        APP_SECRET.encode(),
        data_check_string.encode(),
        hashlib.sha256,
    ).digest()
    params["sign"] = base64.urlsafe_b64encode(decoded_digest).decode().rstrip("=")

    with pytest.raises(AuthError):
        verify_vk_launch_params(urlencode(params), APP_SECRET, app_id=APP_ID)


def test_padded_signature_is_accepted() -> None:
    params = {
        "vk_app_id": str(APP_ID),
        "vk_user_id": "555",
        "vk_first_name": "Иван",
    }
    params["sign"] = _sign(params) + "="

    result = verify_vk_launch_params(urlencode(params), APP_SECRET)

    assert result["vk_user_id"] == 555


def test_app_id_mismatch_is_rejected() -> None:
    with pytest.raises(AuthError):
        verify_vk_launch_params(_launch_params(app_id=1), APP_SECRET, app_id=APP_ID)


def test_missing_app_id_is_rejected_when_configured() -> None:
    params = {
        "vk_user_id": "555",
        "vk_language": "ru",
    }
    params["sign"] = _sign(params)

    with pytest.raises(AuthError):
        verify_vk_launch_params(urlencode(params), APP_SECRET, app_id=APP_ID)


def test_app_id_is_not_checked_when_not_configured() -> None:
    result = verify_vk_launch_params(
        _launch_params(app_id=999), APP_SECRET, app_id=None
    )

    assert result["app_id"] == 999


def test_missing_vk_user_id_is_rejected() -> None:
    params = {"vk_app_id": str(APP_ID)}
    params["sign"] = _sign(params)

    with pytest.raises(AuthError):
        verify_vk_launch_params(urlencode(params), APP_SECRET, app_id=APP_ID)


@pytest.mark.parametrize("raw_id", ["", "0", "-1", "abc"])
def test_invalid_vk_user_id_is_rejected(raw_id: str) -> None:
    params = {"vk_app_id": str(APP_ID), "vk_user_id": raw_id}
    params["sign"] = _sign(params)

    with pytest.raises(AuthError):
        verify_vk_launch_params(urlencode(params), APP_SECRET, app_id=APP_ID)


def test_missing_sign_is_rejected() -> None:
    with pytest.raises(AuthError):
        verify_vk_launch_params("vk_app_id=1&vk_user_id=555", APP_SECRET)


def test_empty_app_secret_is_rejected() -> None:
    with pytest.raises(AuthError):
        verify_vk_launch_params(_launch_params(), "")


def test_vk_token_keeps_platform() -> None:
    token = create_access_token(
        555, "secret", ttl_seconds=60, now=NOW, platform=PLATFORM_VK
    )

    identity = verify_access_token_identity(token, "secret", now=NOW + 1)

    assert identity == AuthIdentity(platform=PLATFORM_VK, user_id=555)
    assert identity.vk_user_id == 555
    assert identity.telegram_user_id is None


def test_legacy_token_without_platform_claim_is_telegram() -> None:
    from jwt import encode

    token = encode(
        {"sub": "777", "iat": NOW, "exp": NOW + 60},
        "secret",
        algorithm="HS256",
    )

    identity = verify_access_token_identity(token, "secret", now=NOW)

    assert identity == AuthIdentity(platform=PLATFORM_TELEGRAM, user_id=777)


def test_resolve_without_bearer_accepts_vk_id() -> None:
    assert resolve_user_identity(None, 555, None) == UserIdentity(vk_user_id=555)


def test_resolve_without_bearer_rejects_both_ids() -> None:
    with pytest.raises(HTTPException) as exc_info:
        resolve_user_identity(777, 555, None)

    assert exc_info.value.status_code == 400


def test_resolve_without_bearer_requires_any_id() -> None:
    with pytest.raises(HTTPException) as exc_info:
        resolve_user_identity(None, None, None)

    assert exc_info.value.status_code == 401


def test_vk_bearer_ignores_matching_explicit_vk_id() -> None:
    bearer = AuthIdentity(platform=PLATFORM_VK, user_id=555)

    assert resolve_user_identity(None, 555, bearer) == UserIdentity(vk_user_id=555)


def test_vk_bearer_rejects_foreign_telegram_id() -> None:
    bearer = AuthIdentity(platform=PLATFORM_VK, user_id=555)

    with pytest.raises(HTTPException) as exc_info:
        resolve_user_identity(777, None, bearer)

    assert exc_info.value.status_code == 403


def test_telegram_bearer_rejects_foreign_vk_id() -> None:
    bearer = AuthIdentity(platform=PLATFORM_TELEGRAM, user_id=777)

    with pytest.raises(HTTPException) as exc_info:
        resolve_user_identity(None, 555, bearer)

    assert exc_info.value.status_code == 403
