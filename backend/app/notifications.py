"""Гибкие уведомления о дедлайнах (Шаг 24.1).

Модуль держит три вещи, которых нет в `crud.py` общего назначения:

1. настройки напоминаний (1-к-1 с пользователем, дефолты при отсутствии строки);
2. расчёт «кому и когда слать» в МЕСТНОМ времени пользователя с 60-минутным
   окном догона и защитой от повторной отправки после рестарта;
3. сборку готовой сводки (`DueNotificationOut`), которую бот/планировщик
   только форматирует — никакой логики выбора заданий на стороне клиента.

Всё считается офлайн, на стандартном `datetime.timezone(timedelta(...))`:
зависимости от `tzdata` нет, смещение хранится в минутах от UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.app import crud
from backend.app.models import (
    Completion,
    HomeworkItem,
    NotificationSettings,
    User,
)
from backend.app.schemas import (
    ALLOWED_NOTIFY_DAYS_BEFORE,
    DueNotificationOut,
    NotificationBucketOut,
    NotificationHomeworkOut,
    NotificationSettingsUpdateRequest,
    normalize_days_before,
)

# Настройки по умолчанию: строка в БД может отсутствовать, и тогда пользователь
# ведёт себя ровно так, как будто она есть с этими значениями.
DEFAULT_ENABLED = True
DEFAULT_NOTIFY_TIME = "19:00"
DEFAULT_DAYS_BEFORE = "1"
DEFAULT_INCLUDE_OVERDUE = True
# 180 минут = UTC+3 (МСК). Дефолт выбран под целевую аудиторию MVP.
DEFAULT_TIMEZONE_OFFSET_MINUTES = 180
DEFAULT_TIMEZONE_IS_MANUAL = False

# Окно догона: если контейнер поднялся/проснулся в пределах часа после
# назначенного времени, сводка всё равно уйдёт (а не потеряется до завтра).
NOTIFICATION_WINDOW_SECONDS = 3600


def parse_days_before(value: str | None) -> list[int]:
    """CSV горизонтов → отсортированный список допустимых целых.

    Мусор и значения вне `{0,1,2,3,7}` молча отбрасываются: строка в БД уже
    прошла валидацию схемы, а ручная правка не должна ронять рассылку.
    """
    if not value:
        return []
    days: list[int] = []
    for chunk in value.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            number = int(chunk)
        except ValueError:
            continue
        if number in ALLOWED_NOTIFY_DAYS_BEFORE:
            days.append(number)
    return sorted(set(days))


def format_days_before(days: list[int]) -> str:
    """Отсортированный список горизонтов → CSV для хранения."""
    return ",".join(str(day) for day in sorted(set(days)))


def _parse_notify_time(value: str | None) -> tuple[int, int]:
    """"HH:MM" → (часы, минуты). Битое значение — дефолт 19:00."""
    raw = value or DEFAULT_NOTIFY_TIME
    try:
        hours_str, minutes_str = raw.split(":")
        hours, minutes = int(hours_str), int(minutes_str)
    except (ValueError, AttributeError):
        return 19, 0
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return 19, 0
    return hours, minutes


@dataclass(frozen=True)
class SettingsSnapshot:
    """Настройки в памяти: одинаково для существующей строки и дефолтов."""

    enabled: bool
    notify_time: str
    days_before: list[int]
    include_overdue: bool
    timezone_offset_minutes: int
    timezone_is_manual: bool
    last_notified_date: date | None


def _snapshot(row: NotificationSettings) -> SettingsSnapshot:
    return SettingsSnapshot(
        enabled=row.enabled,
        notify_time=row.notify_time,
        days_before=parse_days_before(row.days_before),
        include_overdue=row.include_overdue,
        timezone_offset_minutes=row.timezone_offset_minutes,
        timezone_is_manual=row.timezone_is_manual,
        last_notified_date=row.last_notified_date,
    )


def _default_snapshot() -> SettingsSnapshot:
    return SettingsSnapshot(
        enabled=DEFAULT_ENABLED,
        notify_time=DEFAULT_NOTIFY_TIME,
        days_before=parse_days_before(DEFAULT_DAYS_BEFORE),
        include_overdue=DEFAULT_INCLUDE_OVERDUE,
        timezone_offset_minutes=DEFAULT_TIMEZONE_OFFSET_MINUTES,
        timezone_is_manual=DEFAULT_TIMEZONE_IS_MANUAL,
        last_notified_date=None,
    )


def get_notification_settings(
    session: Session, user_id: int
) -> NotificationSettings | None:
    """Строка настроек пользователя или None (дефолты в этом случае)."""
    return session.get(NotificationSettings, user_id)


def get_or_create_notification_settings(
    session: Session, user_id: int
) -> NotificationSettings:
    """Строка настроек, при отсутствии — создаётся с дефолтами (`flush`).

    `commit()` остаётся за роутером, как и во всём CRUD проекта.
    """
    row = get_notification_settings(session, user_id)
    if row is not None:
        return row
    row = NotificationSettings(
        user_id=user_id,
        enabled=DEFAULT_ENABLED,
        notify_time=DEFAULT_NOTIFY_TIME,
        days_before=DEFAULT_DAYS_BEFORE,
        include_overdue=DEFAULT_INCLUDE_OVERDUE,
        timezone_offset_minutes=DEFAULT_TIMEZONE_OFFSET_MINUTES,
        timezone_is_manual=DEFAULT_TIMEZONE_IS_MANUAL,
        last_notified_date=None,
    )
    session.add(row)
    session.flush()
    return row


def update_notification_settings(
    session: Session,
    user_id: int,
    payload: NotificationSettingsUpdateRequest,
) -> NotificationSettings:
    """Применить только переданные поля (`model_fields_set`).

    Правила часового пояса:
    - `timezone_offset_minutes` — ручная установка: пояс меняется, а флаг
      `timezone_is_manual` становится True, если его не передали явно;
    - `auto_timezone_offset_minutes` — автосинхронизация из Mini App: меняет
      пояс ТОЛЬКО при `timezone_is_manual == False` и никогда не включает
      ручной режим.
    """
    row = get_or_create_notification_settings(session, user_id)
    fields = payload.model_fields_set

    if "enabled" in fields and payload.enabled is not None:
        row.enabled = payload.enabled
    if "notify_time" in fields and payload.notify_time is not None:
        row.notify_time = payload.notify_time
    if "days_before" in fields and payload.days_before is not None:
        row.days_before = format_days_before(
            normalize_days_before(payload.days_before)
        )
    if "include_overdue" in fields and payload.include_overdue is not None:
        row.include_overdue = payload.include_overdue

    if "timezone_offset_minutes" in fields and payload.timezone_offset_minutes is not None:
        row.timezone_offset_minutes = payload.timezone_offset_minutes
        if "timezone_is_manual" in fields:
            if payload.timezone_is_manual is not None:
                row.timezone_is_manual = payload.timezone_is_manual
        else:
            # Явная ручная установка пояса по умолчанию закрепляет его.
            row.timezone_is_manual = True
    elif "timezone_is_manual" in fields and payload.timezone_is_manual is not None:
        row.timezone_is_manual = payload.timezone_is_manual

    if (
        "auto_timezone_offset_minutes" in fields
        and payload.auto_timezone_offset_minutes is not None
        and not row.timezone_is_manual
    ):
        row.timezone_offset_minutes = payload.auto_timezone_offset_minutes

    session.flush()
    return row


def _notification_homework_out(
    item: HomeworkItem, resolved: date
) -> NotificationHomeworkOut:
    return NotificationHomeworkOut(
        id=item.id,
        subject=item.subject.name if item.subject is not None else None,
        description=item.description or "",
        # В колонке `deadline` у плавающего задания пусто, поэтому в сводку
        # идёт ДЕЙСТВУЮЩИЙ срок, посчитанный для этого пользователя.
        deadline=resolved,
        is_personal=item.personal_user_id is not None,
        attachments_count=len(item.attachments),
    )


def _collect_user_homework(
    session: Session, user: User, trigger_date: date
) -> list[tuple[HomeworkItem, date]]:
    """Актуальные задания пользователя с посчитанным сроком.

    Та же видимость, что в `GET /homework`: задания своей группы, групповые
    плюс СВОИ личные, не выполненные этим пользователем, не архивные.
    Срок — действующий для пользователя (личное расписание перекрывает
    общее), поэтому используется `crud.resolve_homework_deadlines`.
    """
    if user.group_id is None:
        return []

    completed_subquery = select(Completion.homework_item_id).where(
        Completion.user_id == user.id
    )
    stmt = (
        select(HomeworkItem)
        .options(
            joinedload(HomeworkItem.subject),
            selectinload(HomeworkItem.attachments),
        )
        .where(
            HomeworkItem.group_id == user.group_id,
            or_(
                HomeworkItem.personal_user_id.is_(None),
                HomeworkItem.personal_user_id == user.id,
            ),
            HomeworkItem.id.notin_(completed_subquery),
        )
    )
    items = list(session.scalars(stmt).all())
    deadlines = crud.resolve_homework_deadlines(
        session, user.group_id, items, user_id=user.id
    )

    # Архив — тот же порог, что в списке ДЗ, но относительно trigger_date,
    # а не «сегодня»: рассылка за вчера не должна внезапно менять набор.
    cutoff = trigger_date - timedelta(days=crud.ARCHIVED_GRACE_DAYS)
    result: list[tuple[HomeworkItem, date]] = []
    for item in items:
        resolved = deadlines.get(item.id)
        if resolved is None:
            continue
        if resolved < cutoff:
            continue
        result.append((item, resolved))
    return result


def _trigger_date_for(
    snapshot: SettingsSnapshot, now_utc: datetime
) -> date | None:
    """За какую локальную дату слать сводку прямо сейчас (или None).

    Окно — [назначенное время, +60 минут) по МЕСТНОМУ времени пользователя.
    Проверяются сегодняшняя и вчерашняя дата: это ловит переход через полночь
    (напоминание на 23:45, контейнер проснулся в 00:10). Дубль исключён:
    `last_notified_date == trigger_date` означает «за эту дату уже отправлено».
    """
    tz = timezone(timedelta(minutes=snapshot.timezone_offset_minutes))
    local_now = now_utc.astimezone(tz)
    hours, minutes = _parse_notify_time(snapshot.notify_time)

    for trigger_date in (local_now.date(), local_now.date() - timedelta(days=1)):
        trigger_dt = datetime(
            trigger_date.year,
            trigger_date.month,
            trigger_date.day,
            hours,
            minutes,
            tzinfo=tz,
        )
        elapsed = (local_now - trigger_dt).total_seconds()
        if 0 <= elapsed < NOTIFICATION_WINDOW_SECONDS:
            if snapshot.last_notified_date != trigger_date:
                return trigger_date
            return None
    return None


def collect_due_notifications(
    session: Session,
    *,
    now_utc: datetime,
    platform: str | None = None,
) -> list[DueNotificationOut]:
    """Кому и что отправить в этот момент (по местному времени каждого).

    Пользователи без строки настроек получают дефолты (LEFT OUTER JOIN).
    Молчание — норма: если за дату нечего показать (всё выполнено, нет
    подходящих сроков или выключен `include_overdue` без горизонтов),
    пользователь в результат НЕ попадает.

    `platform` (Шаг 27.1): "telegram" — только пользователи с
    telegram_user_id, "vk" — только с vk_user_id. None — все, как раньше:
    бот-планировщик до VK не меняет поведение.
    """
    if now_utc.tzinfo is None:
        # Защита от наивного времени: трактуем его как UTC, а не как локальное
        # время процесса (иначе результат зависел бы от TZ сервера).
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    stmt = (
        select(User, NotificationSettings)
        .outerjoin(
            NotificationSettings,
            NotificationSettings.user_id == User.id,
        )
        .where(User.group_id.is_not(None))
        .order_by(User.id.asc())
    )
    if platform == "telegram":
        stmt = stmt.where(User.telegram_user_id.is_not(None))
    elif platform == "vk":
        stmt = stmt.where(User.vk_user_id.is_not(None))

    rows = session.execute(stmt).all()

    results: list[DueNotificationOut] = []
    for user, settings_row in rows:
        snapshot = (
            _snapshot(settings_row)
            if settings_row is not None
            else _default_snapshot()
        )
        if not snapshot.enabled:
            continue
        if not snapshot.include_overdue and not snapshot.days_before:
            continue

        trigger_date = _trigger_date_for(snapshot, now_utc)
        if trigger_date is None:
            continue

        items = _collect_user_homework(session, user, trigger_date)

        overdue: list[tuple[HomeworkItem, date]] = []
        buckets: dict[int, list[tuple[HomeworkItem, date]]] = {
            day: [] for day in snapshot.days_before
        }
        for item, resolved in items:
            diff = (resolved - trigger_date).days
            if diff < 0:
                if snapshot.include_overdue:
                    overdue.append((item, resolved))
            elif diff in buckets:
                buckets[diff].append((item, resolved))

        overdue.sort(key=lambda pair: (pair[1], pair[0].id))
        overdue_out = [
            _notification_homework_out(item, resolved)
            for item, resolved in overdue
        ]

        upcoming: list[NotificationBucketOut] = []
        for day in snapshot.days_before:
            bucket = buckets[day]
            if not bucket:
                continue
            bucket.sort(key=lambda pair: (pair[1], pair[0].id))
            upcoming.append(
                NotificationBucketOut(
                    days_before=day,
                    target_date=trigger_date + timedelta(days=day),
                    items=[
                        _notification_homework_out(item, resolved)
                        for item, resolved in bucket
                    ],
                )
            )

        if not overdue_out and not upcoming:
            continue

        results.append(
            DueNotificationOut(
                user_id=user.id,
                telegram_user_id=user.telegram_user_id,
                vk_user_id=user.vk_user_id,
                local_date=trigger_date,
                timezone_offset_minutes=snapshot.timezone_offset_minutes,
                overdue=overdue_out,
                upcoming=upcoming,
            )
        )
    return results


def mark_notification_sent(
    session: Session, *, user_id: int, local_date: date
) -> NotificationSettings:
    """Запомнить, что сводка за `local_date` доставлена (upsert строки)."""
    row = get_or_create_notification_settings(session, user_id)
    row.last_notified_date = local_date
    session.flush()
    return row
