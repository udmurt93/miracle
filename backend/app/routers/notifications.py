"""Роутер уведомлений о дедлайнах (Шаг 24.1).

Пользовательские настройки доступны по Bearer-токену Mini App или legacy
`telegram_user_id` (как и остальные роутеры). Сервисные эндпоинты рассылки
(`/due`, `/mark-sent`) — для планировщика: они защищены заголовком
`X-Internal-Secret`, если в конфиге задан `INTERNAL_API_SECRET`.
"""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.orm import Session

from backend.app import crud, notifications
from backend.app.auth import (
    BearerIdentity,
    UserIdentity,
    resolve_user_identity,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import NotificationSettings, User
from backend.app.schemas import (
    DueNotificationOut,
    NotificationMarkSentRequest,
    NotificationSettingsOut,
    NotificationSettingsUpdateRequest,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _utc_now() -> datetime:
    """Текущее время UTC. Отдельная функция — чтобы тесты подменяли «сейчас»."""
    return datetime.now(timezone.utc)


def _to_settings_out(row: NotificationSettings) -> NotificationSettingsOut:
    return NotificationSettingsOut(
        enabled=row.enabled,
        notify_time=row.notify_time,
        days_before=notifications.parse_days_before(row.days_before),
        include_overdue=row.include_overdue,
        timezone_offset_minutes=row.timezone_offset_minutes,
        timezone_is_manual=row.timezone_is_manual,
    )


def _resolve_user(session: Session, identity: UserIdentity) -> User:
    user = crud.find_user_by_identity(session, identity)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def require_internal_secret(
    x_internal_secret: str | None = Header(default=None),
) -> None:
    """Проверить X-Internal-Secret, если секрет задан в конфиге.

    Пустой `INTERNAL_API_SECRET` означает «проверка выключена» — это режим
    локальной разработки и тестов. Сравнение — `hmac.compare_digest`, чтобы
    не давать тайминговую утечку.
    """
    expected = get_settings().internal_api_secret
    if not expected:
        return
    if not x_internal_secret or not hmac.compare_digest(expected, x_internal_secret):
        raise HTTPException(status_code=403, detail="Invalid internal secret")


@router.get("/settings", response_model=NotificationSettingsOut)
def get_notification_settings_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> NotificationSettingsOut:
    """Действующие настройки напоминаний текущего пользователя.

    Отсутствие строки — не ошибка: возвращаются дефолты, и строка создаётся,
    чтобы клиент мог сразу делать PATCH.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user = _resolve_user(session, identity)
    row = notifications.get_or_create_notification_settings(session, user.id)
    session.commit()
    session.refresh(row)
    return _to_settings_out(row)


@router.patch("/settings", response_model=NotificationSettingsOut)
def update_notification_settings_endpoint(
    payload: NotificationSettingsUpdateRequest,
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> NotificationSettingsOut:
    """Частично обновить настройки текущего пользователя."""
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user = _resolve_user(session, identity)
    row = notifications.update_notification_settings(session, user.id, payload)
    session.commit()
    session.refresh(row)
    return _to_settings_out(row)


@router.get(
    "/due",
    response_model=list[DueNotificationOut],
    dependencies=[Depends(require_internal_secret)],
)
def due_notifications_endpoint(
    platform: Literal["telegram", "vk"] | None = None,
    session: Session = Depends(get_db),
) -> list[DueNotificationOut]:
    """Готовые сводки на текущий момент (для планировщика).

    `platform` (Шаг 27.1): "telegram"/"vk" — только пользователи этой
    платформы; без параметра — все, как раньше (Telegram-бот не меняется).
    """
    return notifications.collect_due_notifications(
        session, now_utc=_utc_now(), platform=platform
    )


@router.post(
    "/mark-sent",
    status_code=204,
    dependencies=[Depends(require_internal_secret)],
)
def mark_sent_endpoint(
    payload: NotificationMarkSentRequest,
    session: Session = Depends(get_db),
) -> Response:
    """Отметить сводку за `local_date` доставленной (защита от дублей)."""
    notifications.mark_notification_sent(
        session, user_id=payload.user_id, local_date=payload.local_date
    )
    session.commit()
    return Response(status_code=204)
