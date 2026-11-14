from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session, joinedload

from backend.app.llm.schemas import ParsedHomework
from backend.app.models import (
    Completion,
    Group,
    HomeworkItem,
    ScheduleEntry,
    Subject,
    User,
)


# Алфавит инвайт-кода без похожих символов: нет O/0, I/1/L.
INVITE_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
INVITE_CODE_LENGTH = 7

# Сколько раз пытаться сгенерировать код, прежде чем сдаться.
MAX_INVITE_CODE_ATTEMPTS = 25

POSTING_POLICY_OWNER_ONLY = "owner_only"
POSTING_POLICY_EVERYONE = "everyone"
POSTING_POLICIES = (POSTING_POLICY_OWNER_ONLY, POSTING_POLICY_EVERYONE)


def generate_invite_code() -> str:
    """Случайный инвайт-код: 7 символов, алфавит без похожих букв/цифр.

    secrets, а не random: код — это фактически пропуск в группу.
    """
    return "".join(
        secrets.choice(INVITE_CODE_ALPHABET) for _ in range(INVITE_CODE_LENGTH)
    )


def _generate_unique_invite_code(session: Session) -> str:
    """Инвайт-код, которого ещё нет в БД (ретрай при коллизии)."""
    for _ in range(MAX_INVITE_CODE_ATTEMPTS):
        code = generate_invite_code()
        taken = session.scalar(select(Group.id).where(Group.invite_code == code))
        if taken is None:
            return code
    raise RuntimeError(
        f"Не удалось сгенерировать уникальный инвайт-код за "
        f"{MAX_INVITE_CODE_ATTEMPTS} попыток"
    )


def get_or_create_bare_user(
    session: Session,
    telegram_user_id: int,
    full_name: str | None = None,
) -> User:
    """Вернуть пользователя по telegram_user_id, создав его при необходимости.

    Пользователь создаётся без группы: он может существовать до того, как
    вступит в группу или создаст свою.
    """
    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
    )
    if user is None:
        user = User(telegram_user_id=telegram_user_id, full_name=full_name)
        session.add(user)
        session.flush()
        return user

    if full_name is not None and user.full_name != full_name:
        user.full_name = full_name
    return user


def create_group(
    session: Session,
    owner_telegram_user_id: int,
    owner_full_name: str | None = None,
) -> tuple[Group, User]:
    """Создать группу, сделав её владельцем указанного пользователя.

    Пользователь становится владельцем и получает право публиковать ДЗ.
    """
    owner = get_or_create_bare_user(
        session, owner_telegram_user_id, owner_full_name
    )
    group = Group(
        invite_code=_generate_unique_invite_code(session),
        owner_user_id=owner.id,
    )
    session.add(group)
    session.flush()

    owner.group_id = group.id
    owner.can_post = True
    session.flush()
    return group, owner


def join_group_by_code(
    session: Session,
    invite_code: str,
    telegram_user_id: int,
    full_name: str | None = None,
) -> Group | None:
    """Присоединить пользователя к группе по инвайт-коду.

    None, если код не найден. Право публикации зависит от posting_policy:
    при "everyone" новый участник сразу может публиковать.

    Модель «один юзер — одна группа»: новое членство замещает старое,
    поэтому group_id перезаписывается всегда, даже если юзер уже состоял
    в другой группе.
    """
    group = session.scalar(select(Group).where(Group.invite_code == invite_code))
    if group is None:
        return None

    user = get_or_create_bare_user(session, telegram_user_id, full_name)
    # Осознанно замещаем группу: это миграция членства, а не то, что
    # get_or_create_bare_user мог бы сделать «случайно».
    user.group_id = group.id
    user.can_post = group.posting_policy == POSTING_POLICY_EVERYONE
    session.flush()
    return group


def user_can_post(session: Session, user: User) -> bool:
    """True, если пользователь может публиковать ДЗ: он владелец или ему разрешили."""
    if user.can_post:
        return True
    if user.group_id is None:
        return False
    group = session.get(Group, user.group_id)
    return group is not None and group.owner_user_id == user.id


def leave_group(session: Session, telegram_user_id: int) -> bool:
    """Выйти из текущей группы.

    False, если пользователя нет или он и так не в группе.
    Выход владельца разрешён: группа не удаляется и не теряет owner_user_id,
    она может остаться «осиротевшей» — для MVP это ожидаемо, не усложняем.
    """
    user = session.scalar(
        select(User).where(User.telegram_user_id == telegram_user_id)
    )
    if user is None or user.group_id is None:
        return False

    user.group_id = None
    user.can_post = False
    session.flush()
    return True


def list_group_members(session: Session, group_id: int) -> list[User]:
    """Участники группы: сначала владелец, затем остальные по времени вступления.

    Порядок при одинаковом created_at добивается по id: у SQLite CURRENT_TIMESTAMP
    секундная точность, и без этого состав был бы недетерминированным.
    """
    stmt = (
        select(User)
        .join(Group, User.group_id == Group.id)
        .where(User.group_id == group_id)
        .order_by(
            case((User.id == Group.owner_user_id, 0), else_=1),
            User.created_at.asc(),
            User.id.asc(),
        )
    )
    return list(session.scalars(stmt).all())


def set_member_can_post(
    session: Session,
    group_id: int,
    target_telegram_user_id: int,
    can_post: bool,
) -> bool:
    """Выдать/снять право публикации участнику группы.

    False, если такого пользователя в этой группе нет.
    """
    user = session.scalar(
        select(User).where(
            User.telegram_user_id == target_telegram_user_id,
            User.group_id == group_id,
        )
    )
    if user is None:
        return False

    user.can_post = can_post
    session.flush()
    return True


def set_posting_policy(session: Session, group_id: int, policy: str) -> None:
    """Сменить политику публикации ДЗ в группе.

    ValueError на невалидное значение политики или отсутствующую группу.
    """
    if policy not in POSTING_POLICIES:
        raise ValueError(
            f"Unknown posting policy {policy!r}; expected one of {POSTING_POLICIES}"
        )

    group = session.get(Group, group_id)
    if group is None:
        raise ValueError(f"Group {group_id} not found")

    group.posting_policy = policy
    session.flush()


def grant_can_post_to_all_members(session: Session, group_id: int) -> None:
    """Разрешить публикацию всем текущим участникам группы."""
    session.execute(
        update(User).where(User.group_id == group_id).values(can_post=True)
    )
    session.flush()


def upsert_schedule_entry(
    session: Session, group_id: int, weekday: int, subject_id: int
) -> ScheduleEntry:
    """Добавить предмет в расписание дня (идемпотентно)."""
    entry = session.scalar(
        select(ScheduleEntry).where(
            ScheduleEntry.group_id == group_id,
            ScheduleEntry.weekday == weekday,
            ScheduleEntry.subject_id == subject_id,
        )
    )
    if entry is None:
        entry = ScheduleEntry(
            group_id=group_id, weekday=weekday, subject_id=subject_id
        )
        session.add(entry)
        session.flush()
    return entry


def delete_schedule_entry(session: Session, group_id: int, entry_id: int) -> bool:
    """Удалить слот расписания своей группы.

    Слот ищется вместе с group_id: чужой слот не удаляется даже при известном
    id. False, если слота нет или он принадлежит другой группе.
    """
    entry = session.scalar(
        select(ScheduleEntry).where(
            ScheduleEntry.id == entry_id,
            ScheduleEntry.group_id == group_id,
        )
    )
    if entry is None:
        return False

    session.delete(entry)
    session.flush()
    return True


def list_schedule(session: Session, group_id: int) -> list[ScheduleEntry]:
    """Расписание группы: по дню недели, затем по id слота.

    Порядок внутри дня — по id, а не по предмету: он стабилен и понятен
    (порядок добавления), тогда как id предмета зависит от момента его
    создания. Предмет подгружается сразу (joinedload), чтобы `entry.subject.name`
    был доступен без лишнего запроса на каждую строку.
    """
    stmt = (
        select(ScheduleEntry)
        .options(joinedload(ScheduleEntry.subject))
        .where(ScheduleEntry.group_id == group_id)
        .order_by(ScheduleEntry.weekday.asc(), ScheduleEntry.id.asc())
    )
    return list(session.scalars(stmt).all())


def get_next_lesson_date(
    session: Session,
    group_id: int,
    subject_id: int,
    after_date: date | None = None,
) -> date | None:
    """Дата ближайшего занятия по предмету СТРОГО после after_date.

    after_date=None → сегодня (date.today()). Дни недели слотов берутся из
    расписания группы для этого предмета; слотов нет → None.

    Сегодняшний день (offset 0) не рассматривается никогда: если единственное
    занятие предмета выпадает на тот же день недели, что и after_date, вернётся
    дата ровно через 7 дней — «срок сдать к занятию», а не «сдать сегодня».
    """
    base = after_date if after_date is not None else date.today()

    weekdays = set(
        session.scalars(
            select(ScheduleEntry.weekday).where(
                ScheduleEntry.group_id == group_id,
                ScheduleEntry.subject_id == subject_id,
            )
        ).all()
    )
    if not weekdays:
        return None

    for offset in range(1, 8):
        candidate = base + timedelta(days=offset)
        if candidate.weekday() in weekdays:
            return candidate
    return None


def _normalize_subject_name(name: str) -> str:
    """Ключ сравнения предметов: без учёта регистра и лишних пробелов.

    Считается в Python, а не SQL `lower()`: встроенный `lower()` в SQLite не
    знает кириллицы, поэтому SQL-сравнение работало бы в Postgres и молча
    ломало тесты на SQLite.
    """
    return name.strip().lower()


def _canonical_subject_name(name: str) -> str:
    """Каноническое написание нового предмета: trim + заглавная первая буква.

    Остальные буквы НЕ трогаются: иначе аббревиатура «ОБЖ» превратилась бы
    в «Обж».
    """
    trimmed = name.strip()
    if not trimmed:
        return trimmed
    return trimmed[0].upper() + trimmed[1:]


def find_subject_by_name(
    session: Session, group_id: int, name: str | None
) -> Subject | None:
    """Найти предмет группы по имени, НИЧЕГО не создавая.

    Read-only версия сопоставления из `get_or_create_subject`: нужна черновику
    ДЗ, который не имеет права писать в БД. None и имя из одних пробелов →
    None. Сравнение то же — регистр и лишние пробелы не важны.
    """
    if name is None:
        return None

    normalized = _normalize_subject_name(name)
    if not normalized:
        return None

    subjects = session.scalars(
        select(Subject).where(Subject.group_id == group_id)
    )
    for subject in subjects:
        if _normalize_subject_name(subject.name) == normalized:
            return subject
    return None


def get_or_create_subject(
    session: Session, group: Group, name: str | None
) -> Subject | None:
    """Вернуть предмет группы по имени. None на входе → None на выходе.

    Сопоставление регистронезависимое и без лишних пробелов: «  математика  »
    находит уже существующую «Математика» и возвращает её (с её написанием).
    Новый предмет создаётся с каноническим написанием (trim + заглавная
    первая буква). Имя из одних пробелов предметом не считается.
    """
    if name is None or not _normalize_subject_name(name):
        return None

    subject = find_subject_by_name(session, group.id, name)
    if subject is None:
        subject = Subject(group_id=group.id, name=_canonical_subject_name(name))
        session.add(subject)
        session.flush()
    return subject


def create_homework(
    session: Session,
    group: Group,
    user: User,
    parsed: ParsedHomework,
    raw_text: str,
) -> HomeworkItem:
    """Сохранить HomeworkItem из результата парсинга."""
    subject = get_or_create_subject(session, group, parsed.subject)
    item = HomeworkItem(
        group_id=group.id,
        subject_id=subject.id if subject is not None else None,
        raw_text=raw_text,
        description=parsed.description,
        deadline=parsed.deadline,
        created_by=user.id,
    )
    session.add(item)
    session.flush()
    return item


def list_homework(session: Session, group_id: int) -> list[HomeworkItem]:
    """Задания группы: по имени предмета, затем по дедлайну (NULLS LAST), затем по created_at."""
    stmt = (
        select(HomeworkItem)
        .outerjoin(Subject, HomeworkItem.subject_id == Subject.id)
        .where(HomeworkItem.group_id == group_id)
        .order_by(
            Subject.name.asc().nulls_last(),
            HomeworkItem.deadline.asc().nulls_last(),
            HomeworkItem.created_at.asc(),
        )
    )
    return list(session.scalars(stmt).all())


def get_recent_homework_for_subject(
    session: Session,
    group_id: int,
    subject_id: int | None,
    days: int = 14,
    limit: int = 10,
) -> list[HomeworkItem]:
    """Недавние задания по предмету для проверки дубликатов.

    subject_id=None → пустой список: дедуп применяем только к заданиям
    с определённым предметом.
    """
    if subject_id is None:
        return []

    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = (
        select(HomeworkItem)
        .where(
            HomeworkItem.group_id == group_id,
            HomeworkItem.subject_id == subject_id,
            HomeworkItem.created_at >= since,
        )
        .order_by(HomeworkItem.created_at.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def toggle_completion(session: Session, homework_item_id: int, user_id: int) -> bool:
    """Переключить отметку выполнения.

    Возвращает True, если задание теперь отмечено выполненным, и False, если
    отметку сняли.
    """
    completion = session.scalar(
        select(Completion).where(
            Completion.homework_item_id == homework_item_id,
            Completion.user_id == user_id,
        )
    )
    if completion is None:
        session.add(
            Completion(homework_item_id=homework_item_id, user_id=user_id)
        )
        session.flush()
        return True

    session.delete(completion)
    session.flush()
    return False
