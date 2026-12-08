from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Группа — виртуальное пространство: присоединение по инвайт-коду,
    # а не по конкретному чату мессенджера.
    invite_code: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    # use_alter=True разрывает цикл FK users <-> groups для DDL: без него
    # create_all/drop_all не могут отсортировать таблицы (SAWarning) и падают
    # на бэкендах без ALTER (SQLite в тестах).
    owner_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", use_alter=True), nullable=False
    )
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    # Кто может публиковать ДЗ: "owner_only" или "everyone".
    posting_policy: Mapped[str] = mapped_column(
        String, nullable=False, server_default="owner_only"
    )
    # Режим расписания: "weekly" (каждую неделю) или "biweekly" (по чётности).
    schedule_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="weekly", server_default="weekly"
    )
    # Понедельник НЕЧЁТНОЙ ("odd") недели — точка отсчёта чередования.
    # Хранится именно понедельник нечётной недели, а не произвольная дата:
    # одна колонка без второго флага однозначно задаёт чётность любой недели.
    parity_anchor: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    # Между groups и users две FK (users.group_id и groups.owner_user_id):
    # foreign_keys обязателен, иначе SQLAlchemy не выберет join-путь.
    owner: Mapped[User] = relationship(
        back_populates="owned_groups",
        foreign_keys="Group.owner_user_id",
    )
    users: Mapped[list[User]] = relationship(
        back_populates="group",
        foreign_keys="User.group_id",
    )
    subjects: Mapped[list[Subject]] = relationship(back_populates="group")
    homework_items: Mapped[list[HomeworkItem]] = relationship(back_populates="group")
    schedule_entries: Mapped[list[ScheduleEntry]] = relationship(
        back_populates="group"
    )


class User(Base):
    __tablename__ = "users"
    # Пользователь принадлежит хотя бы одной платформе. telegram_user_id
    # остаётся unique/index, но теперь nullable: у VK-пользователя его нет.
    __table_args__ = (
        CheckConstraint(
            "telegram_user_id IS NOT NULL OR vk_user_id IS NOT NULL",
            name="ck_users_has_platform_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, nullable=True
    )
    # ID пользователя ВКонтакте. Для VK-бота и VK Mini App — основной
    # идентификатор; у Telegram-пользователей остаётся NULL.
    vk_user_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, nullable=True, index=True
    )
    full_name: Mapped[str | None] = mapped_column(String, nullable=True)
    # Имя и @username из Telegram: нужны для списка участников и профиля.
    # Оба необязательны — Telegram может их не прислать.
    first_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Пользователь существует и вне группы (например, владелец её ещё не создал).
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id"), nullable=True
    )
    can_post: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    group: Mapped[Group | None] = relationship(
        back_populates="users",
        foreign_keys="User.group_id",
    )
    owned_groups: Mapped[list[Group]] = relationship(
        back_populates="owner",
        foreign_keys="Group.owner_user_id",
    )
    created_homework_items: Mapped[list[HomeworkItem]] = relationship(
        back_populates="created_by_user",
        # У homework_items теперь ДВЕ ссылки на users (автор и владелец личного
        # задания), поэтому join-путь нужно указывать явно.
        foreign_keys="HomeworkItem.created_by",
    )
    completions: Mapped[list[Completion]] = relationship(back_populates="user")
    notification_settings: Mapped[NotificationSettings | None] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        UniqueConstraint("group_id", "name", name="uq_subjects_group_id_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    group: Mapped[Group] = relationship(back_populates="subjects")
    homework_items: Mapped[list[HomeworkItem]] = relationship(back_populates="subject")
    schedule_entries: Mapped[list[ScheduleEntry]] = relationship(
        back_populates="subject"
    )


class ScheduleEntry(Base):
    __tablename__ = "schedule_entries"
    # Уникальных индексов по слоту здесь БОЛЬШЕ НЕТ (Шаг 22.1). Раньше были
    # два частичных UNIQUE(group_id, [user_id,] weekday, subject_id, week_type)
    # — по одному на общую и личную область. В вузе один предмет в один день
    # может стоять дважды (лекция и практика, две пары подряд, подгруппы),
    # поэтому такое ограничение запрещало легальное расписание. Идемпотентность
    # добавления больше не гарантируется БД: клиент добавляет ровно то, что
    # прислал, а «тот же самый» слот отличается номером пары, временем,
    # аудиторией или преподавателем.

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), nullable=False)
    # NULL — слот ОБЩЕГО расписания группы; user_id — слот ЛИЧНОГО
    # расписания участника внутри той же группы.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    # 0 = понедельник, 6 = воскресенье.
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)
    subject_id: Mapped[int] = mapped_column(
        ForeignKey("subjects.id"), nullable=False
    )
    # Какие недели занятие: "every" (каждую), "odd" (только нечётные), "even".
    week_type: Mapped[str] = mapped_column(
        String(10), nullable=False, default="every", server_default="every"
    )
    # Порядок пары в дне (1..20). NULL — источник (текст/фото) не сообщил
    # номер, и придумывать его нельзя.
    lesson_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Время начала или интервал пары в свободной форме: "08:00–09:30", "09:45".
    lesson_time: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Аудитория/кабинет и преподаватель — как в исходном расписании.
    room: Mapped[str | None] = mapped_column(String(100), nullable=True)
    teacher: Mapped[str | None] = mapped_column(String(150), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    group: Mapped[Group] = relationship(back_populates="schedule_entries")
    subject: Mapped[Subject] = relationship(back_populates="schedule_entries")


class HomeworkItem(Base):
    __tablename__ = "homework_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), nullable=False)
    subject_id: Mapped[int | None] = mapped_column(
        ForeignKey("subjects.id"), nullable=True
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    # True — срок не задан явно и считается по расписанию: для каждого
    # студента по ЕГО активному расписанию от даты создания задания.
    deadline_from_schedule: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # NULL — групповое ДЗ, видно всей группе. user_id — ЛИЧНОЕ ДЗ только
    # этого участника: оно не попадает ни в чей чужой список, поиск или
    # дедупликацию. Это НЕ автор задания (created_by выше): личное ДЗ
    # создаёт сам участник, но семантика видимости другая.
    personal_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    group: Mapped[Group] = relationship(back_populates="homework_items")
    subject: Mapped[Subject | None] = relationship(back_populates="homework_items")
    created_by_user: Mapped[User] = relationship(
        back_populates="created_homework_items",
        foreign_keys="HomeworkItem.created_by",
    )
    # Каскад на уровне ORM: удаление задания гарантированно убирает вложения и
    # отметки выполнения ДО удаления родителя, иначе FK-ограничение упало бы
    # (в SQLite внешние ключи в тестах вообще не включены, поэтому полагаться
    # только на БД нельзя).
    attachments: Mapped[list[Attachment]] = relationship(
        back_populates="homework_item", cascade="all, delete-orphan"
    )
    completions: Mapped[list[Completion]] = relationship(
        back_populates="homework_item", cascade="all, delete-orphan"
    )


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    homework_item_id: Mapped[int] = mapped_column(
        ForeignKey("homework_items.id"), nullable=False
    )
    # NULL — файл загружен через Mini App/HTTP и лежит на диске (storage_path).
    # Так вложение может существовать без Telegram.
    telegram_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    file_type: Mapped[str] = mapped_column(String, nullable=False)
    # Путь относительно ATTACHMENTS_DIR (POSIX-вид: "12/<uuid>.pdf").
    storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    homework_item: Mapped[HomeworkItem] = relationship(back_populates="attachments")


class Completion(Base):
    __tablename__ = "completions"
    __table_args__ = (
        UniqueConstraint(
            "homework_item_id", "user_id", name="uq_completions_homework_item_id_user_id"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    homework_item_id: Mapped[int] = mapped_column(
        ForeignKey("homework_items.id"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    homework_item: Mapped[HomeworkItem] = relationship(back_populates="completions")
    user: Mapped[User] = relationship(back_populates="completions")


class NotificationSettings(Base):
    """Настройки напоминаний о дедлайнах (Шаг 24.1), 1-к-1 с users.

    Строки может не быть: её отсутствие означает настройки по умолчанию
    (включено, 19:00, за 1 день, с просроченными, UTC+3). Строка создаётся
    только при первом изменении настроек или после первой отправки сводки
    (`last_notified_date`), поэтому у большинства участников её нет.

    Время хранится строкой "HH:MM" и смещением от UTC в минутах, без
    зависимости от tzdata: `datetime.timezone(timedelta(minutes=offset))`
    работает в любом окружении. `timezone_is_manual` защищает ручной выбор
    пояса от автоопределения из Mini App.
    """

    __tablename__ = "notification_settings"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # "HH:MM" по МЕСТНОМУ времени пользователя.
    notify_time: Mapped[str] = mapped_column(
        String(5), nullable=False, default="19:00", server_default="19:00"
    )
    # Отсортированный CSV горизонтов из {0, 1, 2, 3, 7}: "1" или "0,1,3".
    days_before: Mapped[str] = mapped_column(
        String(50), nullable=False, default="1", server_default="1"
    )
    include_overdue: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # Смещение от UTC в минутах; 180 = UTC+3 (МСК).
    timezone_offset_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=180, server_default="180"
    )
    timezone_is_manual: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Локальная дата пользователя, за которую сводка уже доставлена. Защита
    # от повторной отправки после рестарта контейнера в том же часовом окне.
    last_notified_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="notification_settings")
