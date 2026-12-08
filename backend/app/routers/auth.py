"""Роутер авторизации Telegram Mini App."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.auth import (
    PLATFORM_VK,
    AuthError,
    create_access_token,
    get_token_secret,
    verify_telegram_init_data,
    verify_vk_launch_params,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.schemas import (
    TelegramAuthOut,
    TelegramAuthRequest,
    TelegramDevAuthRequest,
    VkAuthRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def normalize_profile_name(value: str | None, limit: int) -> str | None:
    """Обрезать имя/username до лимита; пустая строка — None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped[:limit] or None


def normalize_username(value: str | None) -> str | None:
    """@username без ведущего "@", пустая строка — None."""
    normalized = normalize_profile_name(value, 100)
    if normalized is None:
        return None
    return normalized.lstrip("@") or None


def _auth_response(user, username: str | None, access_token: str) -> TelegramAuthOut:
    """Единый ответ для Telegram- и dev-входа.

    Клиент Mini App ожидает одинаковый контракт: Bearer-токен + текущая
    группа (None — пользователь ещё не вступил ни в одну).
    """
    settings = get_settings()
    return TelegramAuthOut(
        access_token=access_token,
        expires_in=settings.auth_token_ttl_seconds,
        telegram_user_id=user.telegram_user_id,
        vk_user_id=user.vk_user_id,
        username=username,
        group_id=user.group_id,
    )


@router.post("/telegram", response_model=TelegramAuthOut)
def telegram_auth_endpoint(
    payload: TelegramAuthRequest,
    session: Session = Depends(get_db),
) -> TelegramAuthOut:
    """Обменять initData на Bearer-токен.

    Настройки читаются в момент запроса, а не на импорте: тесты подменяют
    TELEGRAM_BOT_TOKEN/AUTH_SECRET через окружение.
    """
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise HTTPException(
            status_code=503,
            detail="Telegram auth is not configured: TELEGRAM_BOT_TOKEN is empty",
        )

    try:
        user_data = verify_telegram_init_data(
            payload.init_data,
            settings.telegram_bot_token,
            max_age_seconds=settings.auth_init_data_max_age_seconds,
        )
        secret = get_token_secret(settings)
        access_token = create_access_token(
            user_data["telegram_user_id"],
            secret,
            ttl_seconds=settings.auth_token_ttl_seconds,
        )
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    user = crud.get_or_create_bare_user(
        session,
        user_data["telegram_user_id"],
        user_data["first_name"],
    )
    first_name = normalize_profile_name(user_data.get("first_name"), 150)
    username = normalize_username(user_data.get("username"))
    if first_name is not None and user.first_name != first_name:
        user.first_name = first_name
    if username is not None and user.username != username:
        user.username = username
    session.commit()
    session.refresh(user)

    return _auth_response(user, user_data["username"], access_token)


@router.post("/vk", response_model=TelegramAuthOut)
def vk_auth_endpoint(
    payload: VkAuthRequest,
    session: Session = Depends(get_db),
) -> TelegramAuthOut:
    """Обменять launch params VK Mini App на Bearer-токен.

    Подпись проверяется тем же способом, что у VK Bridge: HMAC-SHA256 от
    отсортированных `vk_`-параметров, ключ — `VK_APP_SECRET`. Пустой секрет —
    503, как у `/auth/telegram` с пустым токеном бота: конфигурация есть, но
    не готова.
    """
    settings = get_settings()
    if not settings.vk_app_secret:
        raise HTTPException(
            status_code=503,
            detail="VK auth is not configured: VK_APP_SECRET is empty",
        )

    try:
        user_data = verify_vk_launch_params(
            payload.launch_params,
            settings.vk_app_secret,
            app_id=settings.vk_app_id,
        )
        secret = get_token_secret(settings)
        access_token = create_access_token(
            user_data["vk_user_id"],
            secret,
            ttl_seconds=settings.auth_token_ttl_seconds,
            platform=PLATFORM_VK,
        )
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    first_name = normalize_profile_name(
        payload.first_name or user_data.get("first_name"), 150
    )
    username = normalize_username(payload.username)

    user = crud.get_or_create_bare_user(
        session,
        vk_user_id=user_data["vk_user_id"],
        full_name=first_name,
    )
    if first_name is not None and user.first_name != first_name:
        user.first_name = first_name
    if username is not None and user.username != username:
        user.username = username
    session.commit()
    session.refresh(user)

    return _auth_response(user, username, access_token)


@router.post("/dev", response_model=TelegramAuthOut)
def dev_auth_endpoint(
    payload: TelegramDevAuthRequest,
    session: Session = Depends(get_db),
) -> TelegramAuthOut:
    """Локальный вход для браузера. Строго за флагом WEBAPP_DEV_MODE.

    404 (а не 403) — чтобы в продакшене эндпоинт был неотличим от
    несуществующего: никакой информации о конфигурации наружу.
    """
    settings = get_settings()
    if not settings.webapp_dev_mode:
        raise HTTPException(status_code=404, detail="Not Found")

    try:
        secret = get_token_secret(settings)
        access_token = create_access_token(
            payload.telegram_user_id,
            secret,
            ttl_seconds=settings.auth_token_ttl_seconds,
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=503,
            detail="Auth is not configured: TELEGRAM_BOT_TOKEN/AUTH_SECRET is empty",
        ) from exc

    user = crud.get_or_create_bare_user(
        session,
        payload.telegram_user_id,
        payload.username,
    )
    session.commit()
    session.refresh(user)

    return _auth_response(user, payload.username, access_token)
