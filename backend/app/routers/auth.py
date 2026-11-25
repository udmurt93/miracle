"""Роутер авторизации Telegram Mini App."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.auth import (
    AuthError,
    create_access_token,
    get_token_secret,
    verify_telegram_init_data,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.schemas import (
    TelegramAuthOut,
    TelegramAuthRequest,
    TelegramDevAuthRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])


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
    session.commit()
    session.refresh(user)

    return _auth_response(user, user_data["username"], access_token)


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
