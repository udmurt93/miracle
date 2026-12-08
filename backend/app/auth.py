"""Аутентификация Telegram Mini App: проверка initData и Bearer-токены.

Telegram подписывает initData токеном бота: секрет — HMAC-SHA256 от строки
"WebAppData", а `hash` — HMAC-SHA256 от отсортированных полей. Проверка живёт
здесь, а не в роутере, чтобы один и тот же код использовали все эндпоинты.

Bearer-токен — JWT HS256 с `sub` = telegram_user_id и `exp`. Секрет берётся из
`AUTH_SECRET`, а если он не задан — детерминированно выводится из токена бота
(см. `get_token_secret`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import parse_qsl, urlencode

import jwt
from fastapi import Depends, Header, HTTPException

from backend.app.config import get_settings

TOKEN_ALGORITHM = "HS256"
# Платформа, к которой относится `sub` в Bearer-токене. Токены без claim
# (выпущенные до Шага 27.1) считаются Telegram-токенами.
PLATFORM_TELEGRAM = "telegram"
PLATFORM_VK = "vk"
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
    user_id: int,
    secret: str,
    *,
    ttl_seconds: int = 86400,
    now: int | None = None,
    platform: str = PLATFORM_TELEGRAM,
) -> str:
    """Выпустить JWT HS256 с id пользователя в `sub` и платформой.

    `platform` обязателен для VK: один и тот же числовой id может принадлежать
    и Telegram, и VK, поэтому без claim токены были бы взаимозаменяемы.
    Telegram-токены сохраняют прежний контракт (claim тоже пишется, но старые
    токены без него читаются как Telegram).
    """
    issued_at = int(time.time()) if now is None else now
    payload = {
        "sub": str(user_id),
        "iat": issued_at,
        "exp": issued_at + ttl_seconds,
        "platform": platform,
    }
    return jwt.encode(payload, secret, algorithm=TOKEN_ALGORITHM)


@dataclass(frozen=True)
class AuthIdentity:
    """Кто пришёл по Bearer-токену: платформа и её id пользователя."""

    platform: str
    user_id: int

    @property
    def telegram_user_id(self) -> int | None:
        return self.user_id if self.platform == PLATFORM_TELEGRAM else None

    @property
    def vk_user_id(self) -> int | None:
        return self.user_id if self.platform == PLATFORM_VK else None


@dataclass(frozen=True)
class UserIdentity:
    """Пользователь, определённый по токену или legacy-параметру."""

    telegram_user_id: int | None = None
    vk_user_id: int | None = None


def verify_access_token_identity(
    token: str,
    secret: str,
    *,
    now: int | None = None,
) -> AuthIdentity:
    """Проверить JWT и вернуть платформу вместе с id из `sub`."""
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

    platform = payload.get("platform", PLATFORM_TELEGRAM)
    if platform not in (PLATFORM_TELEGRAM, PLATFORM_VK):
        raise AuthError("Access token platform is invalid")

    try:
        return AuthIdentity(platform=platform, user_id=int(payload["sub"]))
    except (TypeError, ValueError) as exc:
        raise AuthError("Access token subject is invalid") from exc


def verify_access_token(
    token: str,
    secret: str,
    *,
    now: int | None = None,
) -> int:
    """Проверить JWT и вернуть id из `sub` (прежний контракт).

    Для VK-токена возвращается vk_user_id; вызывающий, которому важна
    платформа, должен использовать `verify_access_token_identity`.
    """
    return verify_access_token_identity(token, secret, now=now).user_id


def _vk_signature(params: dict[str, str], app_secret: str) -> str:
    """Подпись launch params VK: HMAC-SHA256 по отсортированным `vk_` полям.

    VK подписывает только параметры с префиксом `vk_`, остальные (например,
    `sign` или добавленные клиентом) в расчёт не входят.

    Подписываемая строка — URL-encoded, как её строят официальные примеры VK
    (PHP `http_build_query`, Node `querystring.stringify`, Python
    `urllib.parse.urlencode`): пустые значения остаются `key=`, а запятые и
    не-ASCII символы percent-encoded.
    """
    vk_pairs = sorted(
        (key, value) for key, value in params.items() if key.startswith("vk_")
    )
    data_check_string = urlencode(vk_pairs)
    digest = hmac.new(
        app_secret.encode(),
        data_check_string.encode(),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def verify_vk_launch_params(
    launch_params: str,
    app_secret: str,
    *,
    app_id: int | None = None,
) -> dict:
    """Проверить подпись launch params VK Mini App.

    Возвращает словарь с `vk_user_id`, `first_name`, `last_name`, `app_id`.
    Любая проблема (пустой секрет, битая query-строка, отсутствующий/неверный
    `sign`, отсутствующий или неположительный `vk_user_id`, чужой `vk_app_id`)
    — `AuthError`.
    """
    if not app_secret:
        raise AuthError("VK app secret is not configured")

    try:
        pairs = parse_qsl(
            (launch_params or "").lstrip("?"),
            keep_blank_values=True,
            strict_parsing=True,
        )
    except ValueError as exc:
        raise AuthError("VK launch params are not a valid query string") from exc

    data = dict(pairs)
    received_sign = data.get("sign")
    if not received_sign:
        raise AuthError("VK launch params sign is missing")

    expected_sign = _vk_signature(data, app_secret)
    if not hmac.compare_digest(expected_sign, received_sign.rstrip("=")):
        raise AuthError("VK launch params signature is invalid")

    vk_user_id_raw = data.get("vk_user_id")
    try:
        vk_user_id = int(vk_user_id_raw) if vk_user_id_raw is not None else None
    except (TypeError, ValueError) as exc:
        raise AuthError("VK launch params vk_user_id is invalid") from exc
    if vk_user_id is None or vk_user_id <= 0:
        raise AuthError("VK launch params vk_user_id is missing")

    vk_app_id_raw = data.get("vk_app_id")
    if app_id is not None:
        # Сравниваем строковое представление: launch params всегда строки.
        if vk_app_id_raw is None or str(vk_app_id_raw) != str(app_id):
            raise AuthError("VK launch params vk_app_id does not match")

    return {
        "vk_user_id": vk_user_id,
        "app_id": int(vk_app_id_raw) if vk_app_id_raw else None,
        "first_name": data.get("vk_first_name"),
        "last_name": data.get("vk_last_name"),
    }


def get_token_secret(settings) -> str:
    """Секрет для JWT: AUTH_SECRET, иначе SHA-256 от токена бота."""
    if settings.auth_secret:
        return settings.auth_secret
    if settings.telegram_bot_token:
        return hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest()
    raise AuthError("Auth secret is not configured")


def get_optional_bearer_identity(
    authorization: str | None = Header(default=None),
    x_internal_secret: str | None = Header(default=None),
) -> AuthIdentity | None:
    """FastAPI-dependency: платформа и id из Bearer, либо None без заголовка.

    Заголовок есть, но он битый/просроченный — 401. Legacy-путь без Bearer
    закрывается `X-Internal-Secret`, если `INTERNAL_API_SECRET` задан.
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
        return verify_access_token_identity(token.strip(), secret)
    except AuthError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired access token"
        ) from exc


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


def resolve_user_identity(
    explicit_telegram_id: int | None,
    explicit_vk_id: int | None,
    bearer: AuthIdentity | None,
) -> UserIdentity:
    """Согласовать платформенные id из тела/query с Bearer-токеном.

    Правило (Шаг 27.1):
    - есть Bearer — используется пользователь из токена; явные id другой
      платформы или несовпадающий id — попытка подмены (403);
    - без Bearer — ровно один из `telegram_user_id` / `vk_user_id`;
      оба сразу — 400, ни одного — 401 (прежний контракт).
    """
    if bearer is not None:
        if bearer.platform == PLATFORM_VK:
            if explicit_telegram_id is not None:
                raise HTTPException(
                    status_code=403,
                    detail="telegram_user_id does not match the access token",
                )
            if explicit_vk_id is not None and explicit_vk_id != bearer.user_id:
                raise HTTPException(
                    status_code=403,
                    detail="vk_user_id does not match the access token",
                )
            return UserIdentity(vk_user_id=bearer.user_id)

        if explicit_vk_id is not None:
            raise HTTPException(
                status_code=403,
                detail="vk_user_id does not match the access token",
            )
        if explicit_telegram_id is not None and (
            explicit_telegram_id != bearer.user_id
        ):
            raise HTTPException(
                status_code=403,
                detail="telegram_user_id does not match the access token",
            )
        return UserIdentity(telegram_user_id=bearer.user_id)

    if explicit_telegram_id is not None and explicit_vk_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Provide either telegram_user_id or vk_user_id, not both",
        )
    if explicit_telegram_id is None and explicit_vk_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return UserIdentity(
        telegram_user_id=explicit_telegram_id,
        vk_user_id=explicit_vk_id,
    )


# Аннотации с дефолтом None: FastAPI подставляет сюда dependency, а прямой
# вызов функции в тестах получает None (а не объект Depends).
BearerUserId = Annotated[int | None, Depends(get_optional_bearer_user_id)]
BearerIdentity = Annotated[
    AuthIdentity | None, Depends(get_optional_bearer_identity)
]
