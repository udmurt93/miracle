from __future__ import annotations

import random
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.app import storage
from backend.app.auth import UserIdentity
from backend.app.config import get_settings
from backend.app.llm.schemas import ParsedHomework
from backend.app.models import (
    Attachment,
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

# Режим расписания группы: "weekly" — занятие каждую неделю, "biweekly" —
# с учётом чётности недели (якорь чётности живёт в Group.parity_anchor).
SCHEDULE_MODE_WEEKLY = "weekly"
SCHEDULE_MODE_BIWEEKLY = "biweekly"
ALLOWED_SCHEDULE_MODES = {SCHEDULE_MODE_WEEKLY, SCHEDULE_MODE_BIWEEKLY}

# Тип недели слота: "every" — каждую неделю, "odd"/"even" — только в
# нечётную/чётную. В режиме "weekly" слоты odd/even не срабатывают.
WEEK_TYPE_EVERY = "every"
WEEK_TYPE_ODD = "odd"
WEEK_TYPE_EVEN = "even"
ALLOWED_WEEK_TYPES = {WEEK_TYPE_EVERY, WEEK_TYPE_ODD, WEEK_TYPE_EVEN}

# Чётность недели называется теми же словами, что и тип недели слота:
# слот "odd" нужен ровно в неделю, чья чётность — "odd".
WEEK_PARITIES = (WEEK_TYPE_ODD, WEEK_TYPE_EVEN)

# Горизонт поиска ближайшего занятия: в biweekly полный цикл — две недели,
# поэтому «even»-слот текущей недели может стать только следующим занятием.
BIWEEKLY_LOOKAHEAD_DAYS = 14
WEEKLY_LOOKAHEAD_DAYS = 7

# Сколько дней просроченное задание ещё считается актуальным в списке.
# Дедлайн, прошедший больше недели назад, уезжает в архив.
ARCHIVED_GRACE_DAYS = 7

# Поиск по заданиям: сколько результатов отдавать по умолчанию.
SEARCH_LIMIT = 20
# Сколько keyword/fuzzy-кандидатов отдавать LLM на переранжирование (Шаг 29.7).
# С запасом к SEARCH_LIMIT: модель может убрать нерелевантные, и тогда лимит
# добьётся оставшимися кандидатами, а не пустотой.
SEARCH_CANDIDATE_LIMIT = 30
# Порог триграммного сходства (Жаккар) для фолбэка на опечатки.
FUZZY_MIN_SIMILARITY = 0.25
# Общая основа русских слов: слова не короче 5 символов с общим префиксом 4.
MIN_STEM_LENGTH = 5
STEM_PREFIX_LENGTH = 4

# Слово для поиска — последовательность букв/цифр. Считается в Python, а не
# средствами СУБД: ни SQLite, ни Postgres не дают одинакового результата здесь.
_WORD_RE = re.compile(r"[0-9a-zа-я]+")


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


def find_user_by_identity(session: Session, identity: UserIdentity) -> User | None:
    """Найти пользователя по платформенному id (Telegram или VK)."""
    if identity.telegram_user_id is not None:
        return session.scalar(
            select(User).where(User.telegram_user_id == identity.telegram_user_id)
        )
    if identity.vk_user_id is not None:
        return session.scalar(
            select(User).where(User.vk_user_id == identity.vk_user_id)
        )
    return None


def _find_user_by_platform_id(
    session: Session,
    telegram_user_id: int | None,
    vk_user_id: int | None,
) -> User | None:
    """Найти пользователя по одному из платформенных id."""
    if telegram_user_id is not None:
        return session.scalar(
            select(User).where(User.telegram_user_id == telegram_user_id)
        )
    if vk_user_id is not None:
        return session.scalar(select(User).where(User.vk_user_id == vk_user_id))
    return None


def get_or_create_bare_user(
    session: Session,
    telegram_user_id: int | None = None,
    full_name: str | None = None,
    *,
    vk_user_id: int | None = None,
) -> User:
    """Вернуть пользователя по id платформы, создав его при необходимости.

    Пользователь создаётся без группы: он может существовать до того, как
    вступит в группу или создаст свою. Позиционный контракт
    `(session, telegram_user_id, full_name)` сохранён для старых вызовов;
    VK-пользователь создаётся через keyword `vk_user_id`.
    """
    user = _find_user_by_platform_id(session, telegram_user_id, vk_user_id)
    if user is None:
        user = User(
            telegram_user_id=telegram_user_id,
            vk_user_id=vk_user_id,
            full_name=full_name,
        )
        session.add(user)
        session.flush()
        return user

    if full_name is not None and user.full_name != full_name:
        user.full_name = full_name
    return user


def create_group(
    session: Session,
    owner_telegram_user_id: int | None = None,
    owner_full_name: str | None = None,
    *,
    owner_vk_user_id: int | None = None,
    name: str | None = None,
) -> tuple[Group, User]:
    """Создать группу, сделав её владельцем указанного пользователя.

    Пользователь становится владельцем и получает право публиковать ДЗ.
    Владелец может быть Telegram- или VK-пользователем.
    """
    owner = get_or_create_bare_user(
        session,
        owner_telegram_user_id,
        owner_full_name,
        vk_user_id=owner_vk_user_id,
    )
    group = Group(
        invite_code=_generate_unique_invite_code(session),
        owner_user_id=owner.id,
        name=name,
    )
    session.add(group)
    session.flush()

    owner.group_id = group.id
    owner.can_post = True
    session.flush()
    return group, owner


def regenerate_invite_code(session: Session, group: Group) -> Group:
    """Выдать группе новый инвайт-код; старый сразу перестаёт работать.

    Проверка прав — на роутере: CRUD не знает, кто запросил смену.
    """
    group.invite_code = _generate_unique_invite_code(session)
    session.flush()
    return group


def join_group_by_code(
    session: Session,
    invite_code: str,
    telegram_user_id: int | None = None,
    full_name: str | None = None,
    *,
    vk_user_id: int | None = None,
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

    user = get_or_create_bare_user(
        session, telegram_user_id, full_name, vk_user_id=vk_user_id
    )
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


def can_view_homework(user: User, group: Group, item: HomeworkItem) -> bool:
    """Можно ли участнику ВИДЕТЬ задание (список, поиск, карточка, файлы).

    Групповое задание (`personal_user_id IS NULL`) видит любой участник той же
    группы. Личное — ТОЛЬКО его владелец: для остальных оно неотличимо от
    несуществующего, чтобы не раскрывать чужие задания.
    """
    if item.group_id != group.id:
        return False
    if item.personal_user_id is not None:
        return item.personal_user_id == user.id
    return True


def can_edit_homework(
    session: Session, user: User, group: Group, item: HomeworkItem
) -> bool:
    """Можно ли участнику ПРАВИТЬ/УДАЛЯТЬ задание и его вложения.

    Личное задание правит только его владелец — даже владелец группы не
    получает к нему доступ. Групповое — любой участник с правом публикации
    (владелец группы или участник с `can_post`).
    """
    if item.group_id != group.id:
        return False
    if item.personal_user_id is not None:
        return item.personal_user_id == user.id
    return user_can_post(session, user)


def _delete_personal_homework(session: Session, user: User, group_id: int) -> None:
    """Удалить личные задания участника в группе вместе с файлами вложений.

    Общий шаг выхода из группы и кика: личные задания принадлежат только
    участнику и после потери членства стали бы недоступным мусором.
    """
    personal_items = list(
        session.scalars(
            select(HomeworkItem)
            .options(selectinload(HomeworkItem.attachments))
            .where(
                HomeworkItem.group_id == group_id,
                HomeworkItem.personal_user_id == user.id,
            )
        ).all()
    )
    storage_paths = [
        attachment.storage_path
        for item in personal_items
        for attachment in item.attachments
        if attachment.storage_path
    ]
    subject_ids = {
        item.subject_id for item in personal_items if item.subject_id is not None
    }
    for item in personal_items:
        session.delete(item)
    session.flush()
    # Предмет мог существовать только ради личного задания — тогда он сирота.
    _delete_unused_subjects(session, group_id, subject_ids)

    # Файлы убираем после flush: если транзакция откатится, роутер повторит
    # выход, а «битые» пути в БД уже не останутся.
    base_dir = Path(get_settings().attachments_dir)
    for storage_path in storage_paths:
        storage.delete_attachment_file(base_dir, storage_path)


def _delete_group_with_data(session: Session, group: Group, user: User) -> None:
    """Удалить группу, оставшуюся без участников, вместе с её данными.

    Используется только при выходе последнего участника (он же владелец):
    удалять группу с живыми участниками нельзя. Файлы вложений удаляются
    после того, как строки уже удалены из сессии, — как и при выходе.
    """
    group_id = group.id
    storage_paths = list(
        session.scalars(
            select(Attachment.storage_path)
            .join(HomeworkItem, Attachment.homework_item_id == HomeworkItem.id)
            .where(
                HomeworkItem.group_id == group_id,
                Attachment.storage_path.is_not(None),
            )
        ).all()
    )
    homework_ids = select(HomeworkItem.id).where(
        HomeworkItem.group_id == group_id
    )
    session.execute(
        delete(Completion).where(Completion.homework_item_id.in_(homework_ids))
    )
    session.execute(
        delete(Attachment).where(Attachment.homework_item_id.in_(homework_ids))
    )
    session.execute(
        delete(HomeworkItem).where(HomeworkItem.group_id == group_id)
    )
    session.execute(
        delete(ScheduleEntry).where(ScheduleEntry.group_id == group_id)
    )
    session.execute(delete(Subject).where(Subject.group_id == group_id))

    user.group_id = None
    user.can_post = False
    session.flush()
    session.execute(delete(Group).where(Group.id == group_id))
    # Без expunge объект остался бы в identity map, и `session.get(Group, ...)`
    # вернул бы уже удалённую группу из кэша.
    session.expunge(group)

    base_dir = Path(get_settings().attachments_dir)
    for storage_path in storage_paths:
        storage.delete_attachment_file(base_dir, storage_path)


def _transfer_ownership_or_delete_group(
    session: Session, group: Group, leaving_owner: User
) -> None:
    """Передать владение случайному участнику; если никого нет — удалить группу."""
    candidates = list(
        session.scalars(
            select(User).where(
                User.group_id == group.id,
                User.id != leaving_owner.id,
            )
        ).all()
    )
    if not candidates:
        _delete_group_with_data(session, group, leaving_owner)
        return

    new_owner = random.choice(candidates)
    group.owner_user_id = new_owner.id
    new_owner.can_post = True
    leaving_owner.can_post = False
    session.flush()


def leave_group(
    session: Session,
    telegram_user_id: int | None = None,
    *,
    vk_user_id: int | None = None,
) -> bool:
    """Выйти из текущей группы.

    False, если пользователя нет или он и так не в группе.
    Выход владельца разрешён: владение переходит случайному участнику, а если
    группа осталась пустой — она удаляется вместе с заданиями и расписанием.

    Личные задания участника в этой группе удаляются вместе с файлами их
    вложений на диске: они принадлежали только ему и после выхода стали бы
    недоступным мусором. Групповые задания, созданные им, остаются в группе.
    """
    user = _find_user_by_platform_id(session, telegram_user_id, vk_user_id)
    if user is None or user.group_id is None:
        return False

    group = session.get(Group, user.group_id)
    if group is None:
        # Строка группы исчезла (например, гонка с удалением) — просто выходим.
        user.group_id = None
        user.can_post = False
        session.flush()
        return True

    _delete_personal_homework(session, user, group.id)

    if group.owner_user_id == user.id:
        _transfer_ownership_or_delete_group(session, group, user)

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
    target_telegram_user_id: int | None = None,
    can_post: bool = False,
    *,
    target_vk_user_id: int | None = None,
) -> bool:
    """Выдать/снять право публикации участнику группы.

    False, если такого пользователя в этой группе нет. Участник может быть
    Telegram- или VK-пользователем.
    """
    user = _find_user_by_platform_id(
        session, target_telegram_user_id, target_vk_user_id
    )
    if user is None or user.group_id != group_id:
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


def revoke_can_post_from_all_members(
    session: Session, group_id: int, owner_user_id: int
) -> None:
    """Забрать право публикации у всех участников, кроме владельца.

    Владелец публикует всегда через `user_can_post`, поэтому его собственный
    флаг не трогаем: иначе после «забрать у всех» он остался бы с выключенным
    флагом и в UI выглядел бы обычным участником.
    """
    session.execute(
        update(User)
        .where(User.group_id == group_id, User.id != owner_user_id)
        .values(can_post=False)
    )
    session.flush()


def remove_group_member(session: Session, group: Group, target: User) -> bool:
    """Кикнуть участника из группы (владельца кикнуть нельзя).

    Поведение то же, что при самостоятельном выходе: личные задания и их файлы
    удаляются, групповые задания остаются. Вернуться можно по инвайт-коду.
    """
    if target.group_id != group.id or target.id == group.owner_user_id:
        return False
    _delete_personal_homework(session, target, group.id)
    target.group_id = None
    target.can_post = False
    session.flush()
    return True


def transfer_group_owner(session: Session, group: Group, target: User) -> bool:
    """Передать владение участнику группы.

    Старый владелец остаётся обычным участником: его флаг публикации
    сбрасывается, чтобы «передать роль» означало именно передачу, а не
    дублирование прав. Новый владелец публикует всегда (`user_can_post`).
    """
    if target.group_id != group.id or target.id == group.owner_user_id:
        return False
    previous_owner = session.get(User, group.owner_user_id)
    group.owner_user_id = target.id
    target.can_post = True
    if previous_owner is not None:
        previous_owner.can_post = False
    session.flush()
    return True


def _week_monday(value: date) -> date:
    """Понедельник недели, в которую попадает дата."""
    return value - timedelta(days=value.weekday())


def get_week_parity(target_date: date, parity_anchor: date) -> str:
    """Чётность недели target_date относительно якоря ("odd" или "even").

    parity_anchor — понедельник НЕЧЁТНОЙ недели, поэтому чётное число полных
    недель от него даёт "odd", нечётное — "even". Считаются именно
    понедельники: тогда любой день внутри недели (вт..вс) даёт ту же чётность,
    что и её понедельник, независимо от того, в какой день пришла цель.
    """
    weeks_diff = (
        _week_monday(target_date) - _week_monday(parity_anchor)
    ).days // 7
    return WEEK_TYPE_ODD if weeks_diff % 2 == 0 else WEEK_TYPE_EVEN


def set_group_schedule_mode(
    session: Session,
    group: Group,
    schedule_mode: str,
    current_week_parity: str | None = None,
    today: date | None = None,
) -> Group:
    """Переключить режим расписания группы ("weekly" / "biweekly").

    При включении biweekly нужен якорь чётности: либо уже сохранённый в
    группе, либо current_week_parity — «какая неделя идёт сейчас». Якорь
    всегда хранится понедельником нечётной недели, поэтому при
    current_week_parity="even" отсчёт уезжает на неделю назад: сегодняшняя
    неделя чётная, значит предыдущая — нечётная, она и есть якорь.

    Переход на weekly не удаляет ни слоты, ни parity_anchor: возврат в
    biweekly не должен требовать повторного ввода чётности, а слоты
    odd/even просто перестают учитываться в расчёте дедлайна.
    """
    if schedule_mode not in ALLOWED_SCHEDULE_MODES:
        raise ValueError(
            f"Unknown schedule mode {schedule_mode!r}; "
            f"expected one of {sorted(ALLOWED_SCHEDULE_MODES)}"
        )

    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        if current_week_parity is not None and current_week_parity not in WEEK_PARITIES:
            raise ValueError(
                f"Unknown week parity {current_week_parity!r}; "
                f"expected one of {list(WEEK_PARITIES)}"
            )
        if current_week_parity is not None:
            current_monday = _week_monday(
                today if today is not None else date.today()
            )
            group.parity_anchor = (
                current_monday
                if current_week_parity == WEEK_TYPE_ODD
                else current_monday - timedelta(days=7)
            )
        elif group.parity_anchor is None:
            raise ValueError(
                "biweekly schedule requires parity_anchor or current_week_parity"
            )

    group.schedule_mode = schedule_mode
    session.flush()
    return group


def _schedule_scope(user_id: int | None):
    """Условие «слот принадлежит этой области расписания».

    user_id=None — ОБЩЕЕ расписание группы (user_id IS NULL), иначе — ЛИЧНОЕ
    расписание этого участника. `IS NULL` здесь обязателен: `== None` в SQL
    превратился бы в `user_id = NULL`, что не истинно ни для одной строки.
    """
    if user_id is None:
        return ScheduleEntry.user_id.is_(None)
    return ScheduleEntry.user_id == user_id


def has_group_schedule(session: Session, group_id: int) -> bool:
    """Есть ли у группы хотя бы один слот общего расписания."""
    found = session.scalar(
        select(func.count())
        .select_from(ScheduleEntry)
        .where(
            ScheduleEntry.group_id == group_id,
            ScheduleEntry.user_id.is_(None),
        )
    )
    return bool(found)


def has_personal_schedule(session: Session, group_id: int, user_id: int) -> bool:
    """Есть ли у участника хотя бы один слот личного расписания в группе."""
    found = session.scalar(
        select(func.count())
        .select_from(ScheduleEntry)
        .where(
            ScheduleEntry.group_id == group_id,
            ScheduleEntry.user_id == user_id,
        )
    )
    return bool(found)


def _clean_slot_text(value: str | None) -> str | None:
    """Текст детали слота: trim, схлопнутые пробелы, пустая строка → None.

    Пустая строка в БД означала бы «данные были, но пустые», а это неотличимо
    от NULL в API и ломает сортировку по lesson_time.
    """
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


@dataclass(frozen=True)
class ScheduleSlotInput:
    """Один слот для массового сохранения (Шаг 22.1).

    Отдельный dataclass вместо кортежа из семи элементов: кортеж перестал
    быть читаемым, когда у слота появились номер пары, время, аудитория и
    преподаватель. Тройки (weekday, subject_id, week_type) по-прежнему
    принимаются — старые вызовы не меняются.
    """

    weekday: int
    subject_id: int
    week_type: str = WEEK_TYPE_EVERY
    lesson_number: int | None = None
    lesson_time: str | None = None
    room: str | None = None
    teacher: str | None = None


def _coerce_slot(slot: ScheduleSlotInput | tuple) -> ScheduleSlotInput:
    """Привести слот к `ScheduleSlotInput`: тройка — слот без деталей."""
    if isinstance(slot, ScheduleSlotInput):
        return slot
    weekday, subject_id, week_type = slot
    return ScheduleSlotInput(
        weekday=weekday, subject_id=subject_id, week_type=week_type
    )


def add_schedule_entry(
    session: Session,
    group_id: int,
    weekday: int,
    subject_id: int,
    week_type: str = WEEK_TYPE_EVERY,
    *,
    user_id: int | None = None,
    lesson_number: int | None = None,
    lesson_time: str | None = None,
    room: str | None = None,
    teacher: str | None = None,
) -> ScheduleEntry:
    """Добавить слот в расписание дня.

    user_id=None — общее расписание группы, user_id — личное расписание
    участника: одинаковый слот может существовать в обеих областях.

    Дублей больше не отсекаем (Шаг 22.1): один и тот же предмет в один день
    бывает дважды — лекция и практика, две пары подряд, разные подгруппы.
    Отличает такие слоты номер пары/время/аудитория/преподаватель, а не
    предмет. Поэтому повторный вызов создаёт ВТОРУЮ строку: если клиенту
    нужна идемпотентность, он сравнивает слоты сам (у них есть id).
    """
    if week_type not in ALLOWED_WEEK_TYPES:
        raise ValueError(
            f"Unknown week type {week_type!r}; "
            f"expected one of {sorted(ALLOWED_WEEK_TYPES)}"
        )

    entry = ScheduleEntry(
        group_id=group_id,
        user_id=user_id,
        weekday=weekday,
        subject_id=subject_id,
        week_type=week_type,
        lesson_number=lesson_number,
        lesson_time=_clean_slot_text(lesson_time),
        room=_clean_slot_text(room),
        teacher=_clean_slot_text(teacher),
    )
    session.add(entry)
    session.flush()
    return entry


def upsert_schedule_entry(
    session: Session,
    group_id: int,
    weekday: int,
    subject_id: int,
    week_type: str = WEEK_TYPE_EVERY,
    *,
    user_id: int | None = None,
    lesson_number: int | None = None,
    lesson_time: str | None = None,
    room: str | None = None,
    teacher: str | None = None,
) -> ScheduleEntry:
    """Устаревшее имя `add_schedule_entry` (Шаг 22.1).

    Название осталось ради старых вызовов (бот, тесты, скрипты), но
    «upsert» больше не описывает поведение: слот всегда добавляется, потому
    что два одинаковых предмета в один день — легальное расписание.
    """
    return add_schedule_entry(
        session,
        group_id,
        weekday,
        subject_id,
        week_type,
        user_id=user_id,
        lesson_number=lesson_number,
        lesson_time=lesson_time,
        room=room,
        teacher=teacher,
    )


def delete_schedule_entry(
    session: Session,
    group_id: int,
    entry_id: int,
    user_id: int | None = None,
) -> bool:
    """Удалить слот расписания своей группы в своей области.

    Слот ищется вместе с group_id И областью user_id: чужой слот не удаляется
    даже при известном id, а личный запрос не может снести общий слот (и
    наоборот). False, если слота нет, он в другой группе или в другой области.
    """
    entry = session.scalar(
        select(ScheduleEntry).where(
            ScheduleEntry.id == entry_id,
            ScheduleEntry.group_id == group_id,
            _schedule_scope(user_id),
        )
    )
    if entry is None:
        return False

    session.delete(entry)
    session.flush()
    return True


def list_schedule(
    session: Session,
    group_id: int,
    user_id: int | None = None,
    effective: bool = False,
) -> list[ScheduleEntry]:
    """Расписание: по дню недели, типу недели, затем по id слота.

    user_id=None — общее расписание группы, user_id — личное расписание
    участника (только оно, без подмешивания общего).

    effective=True включает трёхуровневый фолбэк «что реально действует у
    этого участника»: есть личное расписание → оно; иначе общее расписание
    группы; нет ни того ни другого → пустой список. Без user_id флаг ничего
    не меняет: другого расписания у группы нет.

    Порядок — хронологический: день недели, затем номер пары, затем время
    начала (обе колонки nullable — слоты без деталей уезжают в конец дня,
    NULLS LAST), и только потом id как стабильный добор. Предмет не влияет
    на порядок: две пары одного предмета в день должны идти подряд. Предмет
    подгружается сразу (joinedload), чтобы `entry.subject.name` был доступен
    без лишнего запроса на каждую строку.
    """
    scope_user_id = (
        _active_schedule_scope_user_id(session, group_id, user_id)
        if effective and user_id is not None
        else user_id
    )

    stmt = (
        select(ScheduleEntry)
        .options(joinedload(ScheduleEntry.subject))
        .where(
            ScheduleEntry.group_id == group_id,
            _schedule_scope(scope_user_id),
        )
        .order_by(
            ScheduleEntry.weekday.asc(),
            ScheduleEntry.lesson_number.asc().nulls_last(),
            ScheduleEntry.lesson_time.asc().nulls_last(),
            ScheduleEntry.id.asc(),
        )
    )
    return list(session.scalars(stmt).all())


def _active_schedule_scope_user_id(
    session: Session, group_id: int, user_id: int | None
) -> int | None:
    """В чьей области лежит АКТИВНОЕ расписание участника.

    Личное расписание перекрывает общее целиком, а не по отдельным дням:
    участник либо ведёт своё расписание, либо живёт по общему. Поэтому
    возвращается ровно одна область — без слияния двух списков, где один
    и тот же день мог бы прийти из двух источников.
    """
    if user_id is None:
        return None
    if has_personal_schedule(session, group_id, user_id):
        return user_id
    return None


def list_active_schedule_subject_names(
    session: Session, group_id: int, user_id: int | None = None
) -> list[str]:
    """Уникальные канонические названия предметов активного расписания (Шаг 18).

    Именно то, что реально действует у участника: личное расписание, иначе
    общее, иначе пустой список (та же трёхуровневая логика, что в
    `list_schedule(effective=True)`). Порядок — порядок слотов в расписании;
    повторы (один предмет в разные дни) схлопываются.

    Имена нужны промпту разбора ДЗ: если староста пишет «матан», а в паре
    стоит «Математический анализ», задание должно получить точное название
    пары, иначе автодедлайн считать не по чему.
    """
    names: list[str] = []
    seen: set[str] = set()
    for entry in list_schedule(session, group_id, user_id=user_id, effective=True):
        subject = entry.subject
        if subject is None:
            continue
        key = _normalize_subject_name(subject.name)
        if not key or key in seen:
            continue
        seen.add(key)
        names.append(subject.name)
    return names


def copy_group_schedule_to_personal(
    session: Session, group_id: int, user_id: int
) -> list[ScheduleEntry]:
    """Скопировать общее расписание группы в личное расписание участника.

    Текущие личные слоты заменяются копией общего расписания (повторный вызов
    даёт то же состояние). Общие слоты не меняются — это копия, а не перенос.
    Пустое общее расписание даёт пустое личное.

    Копируются ВСЕ детали пары (Шаг 22.1): номер, время, аудитория и
    преподаватель. Иначе личное расписание выглядело бы беднее общего.
    """
    clear_personal_schedule(session, group_id, user_id)

    for group_entry in list_schedule(session, group_id):
        session.add(
            ScheduleEntry(
                group_id=group_id,
                user_id=user_id,
                weekday=group_entry.weekday,
                subject_id=group_entry.subject_id,
                week_type=group_entry.week_type,
                lesson_number=group_entry.lesson_number,
                lesson_time=group_entry.lesson_time,
                room=group_entry.room,
                teacher=group_entry.teacher,
            )
        )
    session.flush()
    return list_schedule(session, group_id, user_id=user_id)


def clear_personal_schedule(
    session: Session, group_id: int, user_id: int
) -> int:
    """Удалить все личные слоты участника. Возвращает число удалённых строк.

    Общее расписание группы не трогается: это разные области (см. частичные
    уникальные индексы), и личный «сброс» не должен менять расписание группы.
    """
    result = session.execute(
        delete(ScheduleEntry).where(
            ScheduleEntry.group_id == group_id,
            ScheduleEntry.user_id == user_id,
        )
    )
    session.flush()
    return int(result.rowcount or 0)


def bulk_save_schedule(
    session: Session,
    group_id: int,
    slots: list[ScheduleSlotInput] | list[tuple[int, int, str]],
    *,
    user_id: int | None = None,
    replace: bool = False,
) -> list[ScheduleEntry]:
    """Сохранить пачку слотов одной области расписания.

    user_id=None — общее расписание группы, user_id — личное расписание
    участника. Слот — `ScheduleSlotInput` (с деталями пары) или прежняя
    тройка `(weekday, subject_id, week_type)`. Все week_type проверяются ДО
    любой записи: иначе один неверный тип в середине списка оставил бы в БД
    половину импорта.

    replace=True заменяет содержимое ТОЛЬКО этой области (личный импорт не
    стирает общее расписание и наоборот). replace=False добавляет пары к уже
    существующим.

    Дубли внутри пачки больше НЕ схлопываются (Шаг 22.1): распознанное
    расписание может содержать две пары одного предмета в один день, и
    молча выбросить вторую значило бы потерять половину дня. Возвращается
    актуальное состояние области, а не только что добавленные строки.
    """
    normalized = [_coerce_slot(slot) for slot in slots]

    for slot in normalized:
        if slot.week_type not in ALLOWED_WEEK_TYPES:
            raise ValueError(
                f"Unknown week type {slot.week_type!r}; "
                f"expected one of {sorted(ALLOWED_WEEK_TYPES)}"
            )

    if replace:
        session.execute(
            delete(ScheduleEntry).where(
                ScheduleEntry.group_id == group_id,
                _schedule_scope(user_id),
            )
        )
        session.flush()

    for slot in normalized:
        add_schedule_entry(
            session,
            group_id,
            slot.weekday,
            slot.subject_id,
            week_type=slot.week_type,
            user_id=user_id,
            lesson_number=slot.lesson_number,
            lesson_time=slot.lesson_time,
            room=slot.room,
            teacher=slot.teacher,
        )

    return list_schedule(session, group_id, user_id=user_id)


def _active_schedule_slots(
    session: Session, group_id: int, user_id: int | None
) -> list[tuple[int, str, int]]:
    """Слоты АКТИВНОГО расписания участника: (weekday, week_type, subject_id)."""
    scope_user_id = _active_schedule_scope_user_id(session, group_id, user_id)
    stmt = select(
        ScheduleEntry.weekday, ScheduleEntry.week_type, ScheduleEntry.subject_id
    ).where(
        ScheduleEntry.group_id == group_id,
        _schedule_scope(scope_user_id),
    )
    return [tuple(row) for row in session.execute(stmt).all()]


def _week_types_by_weekday(
    slots: list[tuple[int, str, int]], subject_id: int | None = None
) -> dict[int, set[str]]:
    """День недели → типы недель, в которые в этот день есть занятие."""
    week_types_by_weekday: dict[int, set[str]] = {}
    for weekday, week_type, slot_subject_id in slots:
        if subject_id is not None and slot_subject_id != subject_id:
            continue
        week_types_by_weekday.setdefault(weekday, set()).add(week_type)
    return week_types_by_weekday


def _next_lesson_date_from_slots(
    week_types_by_weekday: dict[int, set[str]],
    anchor: date | None,
    base: date,
) -> date | None:
    """Ближайшая дата строго после base по готовой карте день→типы недель.

    anchor is None — еженедельный режим (или у группы нет якоря чётности):
    горизонт 7 дней, подходят только слоты "every".
    """
    if not week_types_by_weekday:
        return None

    horizon = (
        BIWEEKLY_LOOKAHEAD_DAYS if anchor is not None else WEEKLY_LOOKAHEAD_DAYS
    )

    for offset in range(1, horizon + 1):
        candidate = base + timedelta(days=offset)
        week_types = week_types_by_weekday.get(candidate.weekday(), set())
        if WEEK_TYPE_EVERY in week_types:
            return candidate
        if anchor is not None and get_week_parity(candidate, anchor) in week_types:
            return candidate
    return None


def _group_parity_anchor(group: Group | None) -> date | None:
    """Якорь чётности, если группа действительно живёт по двум неделям.

    Чётность ВСЕГДА наследуется от группы: личное расписание задаёт только дни
    и типы недель, но не режим. Без якоря (такое возможно лишь прямым апдейтом
    в БД) считаем как weekly — дедлайн лучше не дать, чем упасть на None.
    """
    if group is None:
        return None
    if group.schedule_mode != SCHEDULE_MODE_BIWEEKLY:
        return None
    return group.parity_anchor


def get_next_lesson_date(
    session: Session,
    group_id: int,
    subject_id: int,
    after_date: date | None = None,
    user_id: int | None = None,
) -> date | None:
    """Дата ближайшего занятия по предмету СТРОГО после after_date.

    after_date=None → сегодня (date.today()). Учитывается режим расписания
    группы:

    - "biweekly" с якорем чётности — перебор до 14 дней: дата подходит, если
      в этот день недели есть слот "every" или слот с типом недели, равным
      чётности самой даты. Полный цикл чередования — две недели, поэтому
      горизонт 14, а не 7: иначе «even»-слот текущей недели никогда не
      находился бы, и дедлайн молча пропадал.
    - "weekly" (или якоря нет) — перебор 7 дней, но подходят только слоты
      "every". Слоты odd/even в еженедельном режиме игнорируются: группа,
      вернувшаяся с biweekly, не должна получать дедлайны по чётности.

    Сегодняшний день (offset 0) не рассматривается никогда: если единственное
    занятие предмета выпадает на тот же день недели, что и after_date, вернётся
    дата через неделю (в biweekly — через две, если слот только на другой
    чётности), то есть «срок сдать к занятию», а не «сдать сегодня».

    user_id — личное расписание участника: если оно у него есть в группе, слоты
    берутся только оттуда (личное перекрывает общее целиком), иначе — общие
    слоты группы. Режим и чётность всегда наследуются от группы.
    """
    base = after_date if after_date is not None else date.today()

    slots = _active_schedule_slots(session, group_id, user_id)
    week_types_by_weekday = _week_types_by_weekday(slots, subject_id=subject_id)
    if not week_types_by_weekday:
        return None

    anchor = _group_parity_anchor(session.get(Group, group_id))
    return _next_lesson_date_from_slots(week_types_by_weekday, anchor, base)


def resolve_homework_deadlines(
    session: Session,
    group_id: int,
    items: list[HomeworkItem],
    user_id: int | None = None,
) -> dict[int, date | None]:
    """Сроки сдачи списка заданий ГЛАЗАМИ одного участника.

    Задание с явным сроком (deadline_from_schedule=False) отдаёт свой deadline
    как есть — он одинаков для всех. Задание с deadline_from_schedule=True
    («срок не называли, считается по расписанию») получает дату ближайшего
    занятия строго после ДАТЫ СОЗДАНИЯ задания, а не после сегодня: иначе
    вчерашняя работа каждый день «уезжала» бы вперёд и никогда не становилась
    просроченной.

    Предмета у задания нет → None: считать срок не по чему.

    Всё считается пакетом: один запрос за группой и один запрос за слотами
    активного расписания на весь список (иначе на каждый item вышло бы по два
    запроса — N+1).
    """
    if not items:
        return {}

    needs_schedule = [
        item
        for item in items
        if item.deadline_from_schedule and item.subject_id is not None
    ]

    week_types_by_subject: dict[int, dict[int, set[str]]] = {}
    anchor = None
    if needs_schedule:
        anchor = _group_parity_anchor(session.get(Group, group_id))
        slots = _active_schedule_slots(session, group_id, user_id)
        for item in needs_schedule:
            subject_id = item.subject_id
            if subject_id in week_types_by_subject:
                continue
            week_types_by_subject[subject_id] = _week_types_by_weekday(
                slots, subject_id=subject_id
            )

    deadlines: dict[int, date | None] = {}
    for item in items:
        if not item.deadline_from_schedule:
            deadlines[item.id] = item.deadline
            continue
        if item.subject_id is None:
            deadlines[item.id] = None
            continue
        # created_at у сохранённого задания выставлен server_default; guard —
        # для объекта, который ещё не сбрасывался в БД.
        created = item.created_at.date() if item.created_at else date.today()
        deadlines[item.id] = _next_lesson_date_from_slots(
            week_types_by_subject[item.subject_id], anchor, created
        )
    return deadlines


def get_rebind_candidates(
    session: Session, group_id: int
) -> tuple[list[HomeworkItem], list[Subject]]:
    """Что перепривязать после изменения ОБЩЕГО расписания (Шаг 18).

    Возвращает `(candidates, schedule_subjects)`:
    - `schedule_subjects` — предметы, реально стоящие в общем расписании
      группы (`ScheduleEntry.user_id IS NULL`), а не все предметы группы;
    - `candidates` — задания группы, у которых предмета нет (`subject_id IS
      NULL`) или он не входит в это множество. Только их и имеет смысл
      сопоставлять с новым расписанием.

    Пустое общее расписание → `([], [])`: перепривязывать не к чему.
    Личные расписания здесь не учитываются сознательно — они не имеют права
    менять задания группы.
    """
    group_subject_ids = set(
        session.scalars(
            select(ScheduleEntry.subject_id).where(
                ScheduleEntry.group_id == group_id,
                ScheduleEntry.user_id.is_(None),
            )
        )
    )
    if not group_subject_ids:
        return [], []

    schedule_subjects = list(
        session.scalars(
            select(Subject)
            .where(
                Subject.group_id == group_id,
                Subject.id.in_(group_subject_ids),
            )
            .order_by(Subject.id.asc())
        )
    )

    stmt = (
        select(HomeworkItem)
        .options(joinedload(HomeworkItem.subject))
        .where(
            HomeworkItem.group_id == group_id,
            # Личные задания участников общее расписание не трогает: у них
            # может быть свой взгляд на предмет, а перепривязка чужого
            # личного ДЗ — это изменение данных, которое владелец группы
            # не имеет права делать.
            HomeworkItem.personal_user_id.is_(None),
            or_(
                HomeworkItem.subject_id.is_(None),
                HomeworkItem.subject_id.notin_(group_subject_ids),
            ),
        )
        .order_by(HomeworkItem.id.asc())
    )
    return list(session.scalars(stmt).all()), schedule_subjects


def _subject_is_referenced(session: Session, subject_id: int) -> bool:
    """Есть ли на предмет хоть одна ссылка: задание или слот любого расписания."""
    referenced_homework = session.scalar(
        select(func.count())
        .select_from(HomeworkItem)
        .where(HomeworkItem.subject_id == subject_id)
    )
    if referenced_homework:
        return True
    referenced_schedule = session.scalar(
        select(func.count())
        .select_from(ScheduleEntry)
        .where(ScheduleEntry.subject_id == subject_id)
    )
    return bool(referenced_schedule)


def _delete_unused_subjects(
    session: Session, group_id: int, subject_ids: set[int]
) -> int:
    """Удалить предметы группы, на которые больше никто не ссылается.

    Проверяются ссылки И из заданий, И из расписания (общего и личного):
    предмет, оставшийся только в личном расписании участника, не сирота и
    удалять его нельзя — иначе у студента молча пропадёт пара.
    """
    deleted = 0
    for subject_id in subject_ids:
        subject = session.get(Subject, subject_id)
        if subject is None or subject.group_id != group_id:
            continue
        if _subject_is_referenced(session, subject_id):
            continue
        session.delete(subject)
        deleted += 1
    if deleted:
        session.flush()
    return deleted


def apply_homework_subject_rebind(
    session: Session, group_id: int, mapping: dict[int, int]
) -> int:
    """Перепривязать старые задания к предметам нового общего расписания.

    mapping — {homework_id: new_subject_id} (уже проверенные роутером пары).
    Всё делается строго в рамках `group_id`: чужое задание или чужой предмет
    пропускаются, даже если их id пришли в mapping.

    Срок пересчитывается только у плавающего задания (срок по расписанию или
    его отсутствие): явную дату, которую назвал пользователь, не трогаем.
    Новый срок — ближайшее занятие нового предмета в ОБЩЕМ расписании строго
    после даты создания задания (та же точка отсчёта, что в
    `resolve_homework_deadlines`).

    После перепривязки предметы, на которые больше никто не ссылается,
    удаляются, чтобы не захламлять `known_subjects`. Возвращает число
    обновлённых заданий.
    """
    if not mapping:
        return 0

    updated = 0
    old_subject_ids: set[int] = set()

    for homework_id, new_subject_id in mapping.items():
        item = session.scalar(
            select(HomeworkItem).where(
                HomeworkItem.id == homework_id,
                HomeworkItem.group_id == group_id,
            )
        )
        if item is None:
            continue

        subject = session.scalar(
            select(Subject).where(
                Subject.id == new_subject_id,
                Subject.group_id == group_id,
            )
        )
        if subject is None:
            continue

        if item.subject_id is not None and item.subject_id != new_subject_id:
            old_subject_ids.add(item.subject_id)

        item.subject_id = new_subject_id
        if item.deadline_from_schedule or item.deadline is None:
            created = item.created_at.date() if item.created_at else date.today()
            item.deadline = get_next_lesson_date(
                session,
                group_id,
                new_subject_id,
                after_date=created,
                user_id=None,
            )
            item.deadline_from_schedule = True
        updated += 1

    # Сначала flush: проверка сирот должна видеть новые subject_id.
    session.flush()
    _delete_unused_subjects(session, group_id, old_subject_ids)
    return updated


def sync_floating_deadlines_for_group(session: Session, group_id: int) -> int:
    """Актуализировать сохранённые сроки плавающих заданий группы.

    Дни пар в ОБЩЕМ расписании могли сдвинуться (импорт заменил сетку), а у
    задания с `deadline_from_schedule=True` в колонке лежит кэш прошлого
    расчёта. Пересчёт — та же формула, что в `resolve_homework_deadlines`:
    ближайшее занятие строго после даты создания задания (`created_at`), а не
    после сегодня.

    Возвращает число заданий, у которых срок реально изменился. Участников с
    личным расписанием это не затрагивает: им срок всё равно считается на лету
    в `resolve_homework_deadlines`.
    """
    stmt = select(HomeworkItem).where(
        HomeworkItem.group_id == group_id,
        # Личные задания не синхронизируются с общим расписанием группы.
        HomeworkItem.personal_user_id.is_(None),
        HomeworkItem.deadline_from_schedule.is_(True),
        HomeworkItem.subject_id.is_not(None),
    )
    items = list(session.scalars(stmt).all())

    updated = 0
    for item in items:
        created = item.created_at.date() if item.created_at else date.today()
        new_deadline = get_next_lesson_date(
            session,
            group_id,
            item.subject_id,
            after_date=created,
            user_id=None,
        )
        if item.deadline != new_deadline:
            item.deadline = new_deadline
            updated += 1
    session.flush()
    return updated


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
    attachments: list[dict] | None = None,
    deadline_from_schedule: bool = False,
    personal_user_id: int | None = None,
) -> HomeworkItem:
    """Сохранить HomeworkItem из результата парсинга.

    attachments — список словарей `{"telegram_file_id": ..., "file_type": ...}`
    в том порядке, в каком их прислали. Для вложений из Mini App/HTTP в
    словаре дополнительно лежат `storage_path`, `mime_type`, `file_size`.
    Записи Attachment создаются после самого задания (нужен homework_item_id),
    поэтому flush сначала задания, затем вложений: без него id задания ещё
    нет, а без второго flush у вложений нет id.

    deadline_from_schedule=True — срок не называли, он считается по расписанию
    (см. resolve_homework_deadlines). Значение по умолчанию False сохраняет
    поведение прежних вызовов: явный срок либо его отсутствие.

    personal_user_id=None — ГРУППОВОЕ задание (прежнее поведение); иначе —
    ЛИЧНОЕ задание этого участника, видимое только ему.
    """
    subject = get_or_create_subject(session, group, parsed.subject)
    item = HomeworkItem(
        group_id=group.id,
        subject_id=subject.id if subject is not None else None,
        raw_text=raw_text,
        description=parsed.description,
        deadline=parsed.deadline,
        deadline_from_schedule=deadline_from_schedule,
        created_by=user.id,
        personal_user_id=personal_user_id,
    )
    session.add(item)
    session.flush()

    if attachments:
        for attachment in attachments:
            session.add(
                Attachment(
                    homework_item_id=item.id,
                    telegram_file_id=attachment.get("telegram_file_id"),
                    file_type=attachment.get("file_type") or "document",
                    storage_path=attachment.get("storage_path"),
                    mime_type=attachment.get("mime_type"),
                    file_size=attachment.get("file_size"),
                )
            )
        session.flush()
    return item


def add_attachment(
    session: Session,
    homework_item_id: int,
    attachment: dict,
) -> Attachment:
    """Добавить вложение к уже сохранённому заданию.

    `attachment` — словарь с полями AttachmentCreate + результатами
    сохранения файла (`storage_path`, `mime_type`, `file_size`). Запись
    делается через flush: id нужен для ответа API, commit — в роутере.
    """
    stored = Attachment(
        homework_item_id=homework_item_id,
        telegram_file_id=attachment.get("telegram_file_id"),
        file_type=attachment.get("file_type") or "document",
        storage_path=attachment.get("storage_path"),
        mime_type=attachment.get("mime_type"),
        file_size=attachment.get("file_size"),
    )
    session.add(stored)
    session.flush()
    return stored


def _scheduled_deadline(
    session: Session,
    group_id: int,
    subject_id: int | None,
    user_id: int | None,
    after_date: date | None = None,
) -> date | None:
    """Срок по расписанию для предмета; нет предмета/пары → None.

    user_id — чьё расписание смотреть: для личного задания — его владельца,
    для группового — общее расписание группы (None).
    """
    if subject_id is None:
        return None
    return get_next_lesson_date(
        session,
        group_id,
        subject_id,
        after_date=after_date,
        user_id=user_id,
    )


def update_homework(
    session: Session,
    group: Group,
    item: HomeworkItem,
    *,
    subject_provided: bool = False,
    subject_name: str | None = None,
    description_provided: bool = False,
    description: str | None = None,
    deadline_provided: bool = False,
    deadline: date | None = None,
    deadline_from_schedule_provided: bool = False,
    deadline_from_schedule: bool | None = None,
) -> HomeworkItem:
    """Частично обновить задание с пересчётом срока.

    Флаги `*_provided` — это `payload.model_fields_set`: важно не значение, а
    факт передачи, иначе явный `deadline=null` (снять срок) не отличить от
    «поле не трогали».

    Срок:
    - `deadline_from_schedule=True` — включить плавающий срок и пересчитать
      его по АКТУАЛЬНОМУ предмету от сегодняшнего дня (для личного задания —
      по расписанию владельца, для группового — по общему);
    - явный `deadline` — сохранить как есть и выключить плавающий режим;
    - явный `deadline=null` — снять срок и выключить плавающий режим;
    - смена предмета без deadline-полей у плавающего задания — пересчитать
      срок от даты создания (та же точка отсчёта, что в
      `resolve_homework_deadlines`, иначе старый кэш «уехал» бы вперёд).

    Осиротевший после смены предмет удаляется, если на него больше никто не
    ссылается (ни задания, ни расписание).
    """
    old_subject_id = item.subject_id
    subject_changed = False

    if subject_provided:
        if subject_name is None or not subject_name.strip():
            item.subject = None
        else:
            item.subject = get_or_create_subject(session, group, subject_name)
        new_subject_id = item.subject.id if item.subject is not None else None
        subject_changed = new_subject_id != old_subject_id

    if description_provided:
        item.description = description

    # Присвоение relationship не обновляет FK-атрибут до flush(), поэтому
    # для расчёта срока берём id явно, а не item.subject_id.
    effective_subject_id = (
        (item.subject.id if item.subject is not None else None)
        if subject_provided
        else item.subject_id
    )

    # Чьё расписание брать для плавающего срока: личное — владельца задания.
    schedule_user_id = item.personal_user_id

    if deadline_from_schedule_provided and deadline_from_schedule is True:
        item.deadline_from_schedule = True
        item.deadline = _scheduled_deadline(
            session, group.id, effective_subject_id, schedule_user_id
        )
    elif deadline_provided:
        item.deadline = deadline
        item.deadline_from_schedule = False
    elif deadline_from_schedule_provided and deadline_from_schedule is False:
        # Выключили автопересчёт, но срок не называли — оставляем текущий.
        item.deadline_from_schedule = False
    elif (
        subject_changed
        and item.deadline_from_schedule
        and not deadline_provided
        and not deadline_from_schedule_provided
    ):
        created = item.created_at.date() if item.created_at else date.today()
        item.deadline = _scheduled_deadline(
            session,
            group.id,
            effective_subject_id,
            schedule_user_id,
            after_date=created,
        )

    session.flush()
    if subject_changed and old_subject_id is not None:
        _delete_unused_subjects(session, group.id, {old_subject_id})
    return item


def delete_homework(
    session: Session, group: Group, item: HomeworkItem
) -> list[str]:
    """Удалить задание и вернуть пути его файлов для уборки с диска.

    Вложения и отметки выполнения удаляются каскадом ORM (`cascade="all,
    delete-orphan"` в моделях) ДО родителя — без этого FK-ограничение
    упало бы. Файлы с диска удаляет роутер ПОСЛЕ commit(): если транзакция
    откатится, записи в БД останутся, и они должны остаться рабочими.

    Осиротевший предмет тоже убирается, чтобы не захламлять `known_subjects`.
    """
    storage_paths = [
        attachment.storage_path
        for attachment in item.attachments
        if attachment.storage_path
    ]
    subject_id = item.subject_id
    session.delete(item)
    session.flush()
    if subject_id is not None:
        _delete_unused_subjects(session, group.id, {subject_id})
    return storage_paths


def delete_attachment(session: Session, attachment: Attachment) -> str | None:
    """Удалить вложение из БД и вернуть его путь для уборки с диска.

    Файл удаляет роутер после commit() — по тем же причинам, что в
    `delete_homework`.
    """
    storage_path = attachment.storage_path
    session.delete(attachment)
    session.flush()
    return storage_path


def get_homework_by_id(
    session: Session, group_id: int, homework_id: int
) -> HomeworkItem | None:
    """Задание группы по id; чужое задание — тот же None, что и несуществующее.

    group_id — часть условия, а не отдельная проверка после выборки: иначе
    вложения чужой группы можно было бы прочитать, угадав id.
    """
    return session.scalar(
        select(HomeworkItem)
        .options(
            joinedload(HomeworkItem.subject),
            # Коллекция грузится одним запросом на все задания, а не по запросу
            # на строку. Порядок вложений задаёт сериализатор (см. router):
            # `order_by()` у loader-опций в этой версии SQLAlchemy нет.
            selectinload(HomeworkItem.attachments),
        )
        .where(
            HomeworkItem.id == homework_id,
            HomeworkItem.group_id == group_id,
        )
    )


def list_homework(
    session: Session,
    group_id: int,
    include_archived: bool = False,
    today: date | None = None,
    user_id: int | None = None,
    sort_by: str = "subject",
    scope: str = "all",
) -> list[HomeworkItem]:
    """Задания группы: по имени предмета, затем по действующему сроку, затем по created_at.

    По умолчанию архив скрыт: остаются задания без срока и те, чей дедлайн
    прошёл не более ARCHIVED_GRACE_DAYS дней назад. include_archived=True
    возвращает всё без фильтра по дате. Дата отсчёта инъектируется (`today`),
    чтобы тесты не зависели от календаря.

    `user_id` — чей взгляд на сроки: у задания со сроком по расписанию
    (`deadline_from_schedule`) колонка `deadline` пуста, и настоящий срок
    считается от даты создания по активному расписанию участника. Без
    `user_id` фильтр работает только по явному сроку (старое поведение),
    с ним — по действующему сроку, и schedule-based задания тоже уходят в
    архив, как только срок прошёл больше чем ARCHIVED_GRACE_DAYS дней назад.

    `sort_by` (Шаг 18): "subject" — прежний порядок (предмет → срок →
    created_at), "deadline" — по срочности: ближайший и просроченный срок
    сверху, задания без срока — внизу. В обоих режимах срок — ДЕЙСТВУЮЩИЙ
    (карта `resolve_homework_deadlines`), а не колонка `deadline`.

    `scope` (Шаг 23.1): "all" — групповые + СВОИ личные, "group" — только
    групповые, "personal" — только свои личные. Чужие личные задания не
    возвращаются никогда; без `user_id` (старые вызовы CRUD) фильтр
    видимости не применяется.
    """
    stmt = (
        select(HomeworkItem)
        .options(
            joinedload(HomeworkItem.subject),
            selectinload(HomeworkItem.attachments),
        )
        .outerjoin(Subject, HomeworkItem.subject_id == Subject.id)
        .where(HomeworkItem.group_id == group_id)
    )

    # Видимость: групповые (personal_user_id IS NULL) + собственные личные.
    if user_id is not None:
        stmt = stmt.where(
            or_(
                HomeworkItem.personal_user_id.is_(None),
                HomeworkItem.personal_user_id == user_id,
            )
        )
        if scope == "group":
            stmt = stmt.where(HomeworkItem.personal_user_id.is_(None))
        elif scope == "personal":
            stmt = stmt.where(HomeworkItem.personal_user_id == user_id)
    else:
        if scope == "personal":
            return []
        if scope == "group":
            stmt = stmt.where(HomeworkItem.personal_user_id.is_(None))

    base_day = today if today is not None else date.today()
    cutoff = base_day - timedelta(days=ARCHIVED_GRACE_DAYS)
    sort_by_deadline = sort_by == "deadline"

    if user_id is None:
        if not include_archived:
            # `deadline IS NULL` обязателен: задание без срока не бывает просроченным.
            stmt = stmt.where(
                or_(HomeworkItem.deadline.is_(None), HomeworkItem.deadline >= cutoff)
            )
        if sort_by_deadline:
            stmt = stmt.order_by(
                HomeworkItem.deadline.asc().nulls_last(),
                HomeworkItem.created_at.asc(),
                HomeworkItem.id.asc(),
            )
        else:
            stmt = stmt.order_by(
                Subject.name.asc().nulls_last(),
                HomeworkItem.deadline.asc().nulls_last(),
                HomeworkItem.created_at.asc(),
            )
        return list(session.scalars(stmt).all())

    items = list(session.scalars(stmt).all())
    deadlines = resolve_homework_deadlines(session, group_id, items, user_id=user_id)

    if not include_archived:
        items = [
            item
            for item in items
            if deadlines.get(item.id) is None or deadlines[item.id] >= cutoff
        ]

    if sort_by_deadline:
        # `deadline is None` — отдельный ключ, а не подстановка date.max: задания
        # без срока должны стоять в конце, но не сравниваться по фиктивной дате.
        items.sort(
            key=lambda item: (
                deadlines.get(item.id) is None,
                deadlines.get(item.id) or date.max,
                item.created_at or datetime.min,
                item.id,
            )
        )
        return items

    # Сортировка в Python: действующий срок знает только карта, а в SQL лежит
    # NULL для schedule-based заданий (иначе они всегда висели бы в конце).
    # `deadline is None` — отдельный ключ, а не подстановка date.max: задания
    # без срока должны стоять в конце дня предмета, но не сравниваться по
    # фиктивной дате. id — тай-брейкер для стабильного порядка при равных
    # created_at (пакетное создание).
    items.sort(
        key=lambda item: (
            item.subject is None,
            item.subject.name if item.subject is not None else "",
            deadlines.get(item.id) is None,
            deadlines.get(item.id) or date.max,
            item.created_at or datetime.min,
            item.id,
        )
    )
    return items


def _normalize_search_text(text: str) -> str:
    """Текст для поиска: нижний регистр и «ё» → «е».

    Делается в Python, а не SQL `lower()`: встроенный `lower()` в SQLite не
    знает кириллицы, поэтому SQL-сравнение работало бы в Postgres и молча
    ломало тесты на SQLite (та же причина, что в `_normalize_subject_name`).
    """
    return text.replace("ё", "е").lower()


def _search_words(text: str) -> list[str]:
    """Слова текста (буквы/цифры) в нормализованном виде."""
    return _WORD_RE.findall(_normalize_search_text(text))


def _shares_stem(first: str, second: str) -> bool:
    """Одна ли основа у слов: «сочинение» / «сочинения», «математика» / «математике».

    Признак — общий префикс STEM_PREFIX_LENGTH у слов не короче MIN_STEM_LENGTH.
    Порог по длине нужен, чтобы короткие слова («пара»/«парта») не склеивались.
    """
    if len(first) < MIN_STEM_LENGTH or len(second) < MIN_STEM_LENGTH:
        return False
    return first[:STEM_PREFIX_LENGTH] == second[:STEM_PREFIX_LENGTH]


def _word_tier(query_word: str, item_word: str) -> int:
    """Качество совпадения слова запроса со словом задания: 3/2/1/0."""
    if query_word == item_word:
        return 3
    # Подстрока в обе стороны: «мат» находит «математика» и наоборот.
    if query_word in item_word or item_word in query_word:
        return 2
    if _shares_stem(query_word, item_word):
        return 1
    return 0


def _trigrams(text: str) -> set[str]:
    """Символьные триграммы строки (для строк короче 3 символов — сама строка)."""
    if len(text) < 3:
        return {text} if text else set()
    return {text[index : index + 3] for index in range(len(text) - 2)}


def _jaccard(first: set[str], second: set[str]) -> float:
    if not first or not second:
        return 0.0
    return len(first & second) / len(first | second)


def _fuzzy_similarity(query_words: list[str], item_words: list[str]) -> float:
    """Сходство запроса с заданием по триграммам: среднее по словам запроса.

    Сравниваем КАЖДОЕ слово запроса с ЛУЧШИМ словом задания, а не весь запрос
    с целым текстом: у длинного описания («написать сочинения по картине»)
    триграммы всего текста размываются, и «сачинение» до них не дотягивало бы.
    """
    if not query_words or not item_words:
        return 0.0

    total = 0.0
    for query_word in query_words:
        query_trigrams = _trigrams(query_word)
        total += max(
            _jaccard(query_trigrams, _trigrams(item_word))
            for item_word in item_words
        )
    return total / len(query_words)


def _relevance_score(
    query_words: list[str], item_words: list[str], phrase_found: bool
) -> float:
    """Оценка релевантности задания запросу; 0.0 — задание не подходит.

    Два непересекающихся режима:
    1) точное/морфологическое совпадение слов — доля найденных слов (0..1),
       плюс бонус за точность совпадений и бонус за целую фразу;
    2) нечёткое совпадение по триграммам — только если ни одно слово не
       совпало, поэтому опечатки никогда не обгоняют точные попадания.
    """
    tiers = [
        max((_word_tier(query_word, item_word) for item_word in item_words), default=0)
        for query_word in query_words
    ]
    matched = [tier for tier in tiers if tier > 0]
    if matched:
        coverage = len(matched) / len(query_words)
        quality = sum(matched) / (3 * len(matched))
        score = coverage + 0.5 * quality
        if phrase_found:
            score += 1.0
        return score

    similarity = _fuzzy_similarity(query_words, item_words)
    return similarity if similarity >= FUZZY_MIN_SIMILARITY else 0.0


def search_homework(
    session: Session,
    group_id: int,
    query: str,
    limit: int = SEARCH_LIMIT,
    user_id: int | None = None,
) -> list[HomeworkItem]:
    """Поиск по заданиям группы, включая архивные.

    Область поиска — и предмет, и описание всех заданий группы: фильтр
    ARCHIVED_GRACE_DAYS здесь сознательно НЕ применяется, иначе старое задание
    нельзя было бы найти вообще.

    `user_id` — кто ищет: групповые задания + СВОИ личные. Чужие личные
    задания не должны попадать в поиск никогда, поэтому фильтр видимости
    стоит в SQL, до эвристик. Без `user_id` (старые вызовы CRUD) фильтр не
    применяется.

    Сравнение целиком в Python (см. `_normalize_search_text`): SQLite и Postgres
    без расширений не дают одинаковых `lower()`/триграмм/`tsvector`, а тесты
    идут на SQLite.
    """
    query_words = _search_words(query)
    if not query_words:
        return []
    normalized_query = " ".join(query_words)

    stmt = (
        select(HomeworkItem)
        .options(
            joinedload(HomeworkItem.subject),
            selectinload(HomeworkItem.attachments),
        )
        .where(HomeworkItem.group_id == group_id)
    )
    if user_id is not None:
        stmt = stmt.where(
            or_(
                HomeworkItem.personal_user_id.is_(None),
                HomeworkItem.personal_user_id == user_id,
            )
        )

    items = session.scalars(stmt)

    scored: list[tuple[float, HomeworkItem]] = []
    for item in items:
        subject_name = item.subject.name if item.subject is not None else ""
        item_text = _normalize_search_text(f"{subject_name} {item.description or ''}")
        item_words = _search_words(item_text)
        score = _relevance_score(
            query_words, item_words, phrase_found=normalized_query in item_text
        )
        if score > 0:
            scored.append((score, item))

    # Сначала отбираем порядок «свежие первыми» (это тай-брейк), затем
    # стабильно сортируем по релевантности: при равных очках порядок сохраняется.
    scored.sort(
        key=lambda pair: (pair[1].created_at or datetime.min, pair[1].id), reverse=True
    )
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _score, item in scored[:limit]]


def get_recent_homework_for_subject(
    session: Session,
    group_id: int,
    subject_id: int | None,
    days: int = 14,
    limit: int = 10,
    user_id: int | None = None,
) -> list[HomeworkItem]:
    """Недавние задания по предмету для проверки дубликатов.

    subject_id=None → пустой список: дедуп применяем только к заданиям
    с определённым предметом.

    `user_id` — кто подтверждает задание: дубли ищутся только среди групповых
    заданий и СВОИХ личных. Чужое личное задание не может стать «дубликатом»
    и раскрыть своё существование. Без `user_id` — прежнее поведение (все
    задания группы), чтобы не ломать старые вызовы CRUD.
    """
    if subject_id is None:
        return []

    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = select(HomeworkItem).where(
        HomeworkItem.group_id == group_id,
        HomeworkItem.subject_id == subject_id,
        HomeworkItem.created_at >= since,
    )
    if user_id is not None:
        stmt = stmt.where(
            or_(
                HomeworkItem.personal_user_id.is_(None),
                HomeworkItem.personal_user_id == user_id,
            )
        )
    stmt = stmt.order_by(HomeworkItem.created_at.desc()).limit(limit)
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
