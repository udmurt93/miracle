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
from backend.app.schemas import TelegramAuthOut, TelegramAuthRequest

router = APIRouter(prefix="/auth", tags=["auth"])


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

    return TelegramAuthOut(
        access_token=access_token,
        expires_in=settings.auth_token_ttl_seconds,
        telegram_user_id=user_data["telegram_user_id"],
        username=user_data["username"],
        group_id=user.group_id,
    )
