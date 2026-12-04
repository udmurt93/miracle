"""Аутентификация Telegram Mini App: проверка initData и Bearer-токены.

Telegram подписывает initData токеном бота: секрет — HMAC-SHA256 от строки
"WebAppData", а `hash` — HMAC-SHA256 от отсортированных полей. Проверка живёт
здесь, а не в роутере, чтобы один и тот же код использовали все эндпоинты.

Bearer-токен — JWT HS256 с `sub` = telegram_user_id и `exp`. Секрет берётся из
`AUTH_SECRET`, а если он не задан — детерминированно выводится из токена бота
(см. `get_token_secret`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Annotated
from urllib.parse import parse_qsl

import jwt
from fastapi import Depends, Header, HTTPException

from backend.app.config import get_settings

TOKEN_ALGORITHM = "HS256"
# Допустимое расхождение часов с Telegram: initData, «пришедший из будущего»
# больше чем на 5 минут, считаем подделкой.
FUTURE_TOLERANCE_SECONDS = 300


class AuthError(Exception):
    """initData или Bearer-токен не прошли проверку."""


def _sign_init_data(fields: dict[str, str], bot_token: str) -> str:
    """Посчитать `hash` для полей initData (без самого hash)."""
    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        key=b"WebAppData",
        msg=bot_token.encode(),
        digestmod=hashlib.sha256,
    ).digest()
    return hmac.new(
        key=secret_key,
        msg=data_check_string.encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 86400,
    now: int | None = None,
) -> dict:
    """Проверить подпись и свежесть initData, вернуть данные пользователя.

    Любая проблема (битая query-строка, отсутствие hash/auth_date/user,
    неверная подпись, просроченный или «будущий» auth_date) — `AuthError`.
    """
    if not bot_token:
        raise AuthError("Telegram bot token is not configured")

    try:
        # keep_blank_values нужен для полей вроде query_id=, которые Telegram
        # иногда присылает пустыми.
        pairs = parse_qsl(
            init_data or "",
            keep_blank_values=True,
            strict_parsing=True,
        )
    except ValueError as exc:
        raise AuthError("initData is not a valid query string") from exc

    data = dict(pairs)
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise AuthError("initData hash is missing")

    expected_hash = _sign_init_data(data, bot_token)
    if not hmac.compare_digest(expected_hash, received_hash.lower()):
        raise AuthError("initData signature is invalid")

    auth_date_raw = data.get("auth_date")
    if auth_date_raw is None:
        raise AuthError("initData auth_date is missing")
    try:
        auth_date = int(auth_date_raw)
    except (TypeError, ValueError) as exc:
        raise AuthError("initData auth_date is invalid") from exc

    current_time = int(time.time()) if now is None else now
    if auth_date > current_time + FUTURE_TOLERANCE_SECONDS:
        raise AuthError("initData auth_date is in the future")
    if current_time - auth_date > max_age_seconds:
        raise AuthError("initData has expired")

    user_raw = data.get("user")
    if not user_raw:
        raise AuthError("initData user is missing")
    try:
        user = json.loads(user_raw)
    except (TypeError, ValueError) as exc:
        raise AuthError("initData user is invalid") from exc
    if not isinstance(user, dict):
        raise AuthError("initData user is invalid")

    telegram_user_id = user.get("id")
    if not isinstance(telegram_user_id, int) or isinstance(telegram_user_id, bool):
        raise AuthError("initData user id is missing")

    return {
        "telegram_user_id": telegram_user_id,
        "username": user.get("username"),
        "first_name": user.get("first_name"),
    }


def create_access_token(
    telegram_user_id: int,
    secret: str,
    *,
    ttl_seconds: int = 86400,
    now: int | None = None,
) -> str:
    """Выпустить JWT HS256 с telegram_user_id в `sub`."""
    issued_at = int(time.time()) if now is None else now
    payload = {
        "sub": str(telegram_user_id),
        "iat": issued_at,
        "exp": issued_at + ttl_seconds,
    }
    return jwt.encode(payload, secret, algorithm=TOKEN_ALGORITHM)


def verify_access_token(
    token: str,
    secret: str,
    *,
    now: int | None = None,
) -> int:
    """Проверить JWT и вернуть telegram_user_id из `sub`.

    `exp` проверяется вручную: PyJWT не принимает «текущее время» аргументом,
    а тестам нужна детерминированная проверка без sleep.
    """
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[TOKEN_ALGORITHM],
            options={
                "verify_exp": False,
                # iat тоже проверяем не здесь: PyJWT сверяет его с реальными
                # часами, а тестам нужна инъекция `now`.
                "verify_iat": False,
                "require": ["sub", "exp"],
            },
        )
    except jwt.PyJWTError as exc:
        raise AuthError("Access token is invalid") from exc

    expires_at = payload.get("exp")
    if not isinstance(expires_at, int) or isinstance(expires_at, bool):
        raise AuthError("Access token has no expiration")
    current_time = int(time.time()) if now is None else now
    if current_time >= expires_at:
        raise AuthError("Access token has expired")

    try:
        return int(payload["sub"])
    except (TypeError, ValueError) as exc:
        raise AuthError("Access token subject is invalid") from exc


def get_token_secret(settings) -> str:
    """Секрет для JWT: AUTH_SECRET, иначе SHA-256 от токена бота."""
    if settings.auth_secret:
        return settings.auth_secret
    if settings.telegram_bot_token:
        return hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest()
    raise AuthError("Auth secret is not configured")


def get_optional_bearer_user_id(
    authorization: str | None = Header(default=None),
    x_internal_secret: str | None = Header(default=None),
) -> int | None:
    """FastAPI-dependency: telegram_user_id из Bearer, либо None без заголовка.

    Заголовок есть, но он битый/просроченный — 401. Так Mini App не может
    «тихо откатиться» к legacy-параметру, подсунув чужой id в query.

    Legacy-путь (бот передаёт telegram_user_id без Bearer) закрывается
    `X-Internal-Secret`, если `INTERNAL_API_SECRET` задан. Пустой секрет —
    локальная разработка и тесты: проверка выключена. Один и тот же статус
    401 на отсутствующий и неверный секрет, чтобы не подсказывать атакующему,
    что именно не так.
    """
    if not authorization:
        expected = get_settings().internal_api_secret
        if expected and (
            not x_internal_secret
            or not hmac.compare_digest(expected, x_internal_secret)
        ):
            raise HTTPException(status_code=401, detail="Invalid internal secret")
        return None

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Invalid Authorization header")

    try:
        secret = get_token_secret(get_settings())
        return verify_access_token(token.strip(), secret)
    except AuthError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired access token"
        ) from exc


def resolve_telegram_user_id(
    explicit_id: int | None,
    bearer_id: int | None,
) -> int:
    """Согласовать id из тела/query с id из Bearer-токена.

    Бот по-прежнему передаёт telegram_user_id явно; Mini App — только токен.
    Если переданы оба и они расходятся, это попытка подмены: 403.
    """
    if bearer_id is not None:
        if explicit_id is not None and explicit_id != bearer_id:
            raise HTTPException(
                status_code=403,
                detail="telegram_user_id does not match the access token",
            )
        return bearer_id
    if explicit_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return explicit_id


# Аннотация с дефолтом None: FastAPI подставляет сюда dependency, а прямой
# вызов функции в тестах получает None (а не объект Depends).
BearerUserId = Annotated[int | None, Depends(get_optional_bearer_user_id)]
