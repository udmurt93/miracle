from __future__ import annotations

from datetime import date, datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateGroupRequest(BaseModel):
    # None допустим только вместе с Bearer-токеном Mini App; бот, как и
    # раньше, передаёт id явно.
    telegram_user_id: int | None = None
    full_name: str | None = None


class TelegramAuthRequest(BaseModel):
    """initData, который Mini App получает от Telegram при открытии."""

    init_data: str


class TelegramAuthOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    telegram_user_id: int
    username: str | None = None
    group_id: int | None = None


class GroupStatusOut(BaseModel):
    """Статус группы глазами конкретного пользователя (для онбординга бота).

    Ответ несёт роль и право публикации именно запросившего: боту не нужно
    отдельно спрашивать /users/me.
    """

    id: int
    invite_code: str
    # Готовая ссылка-приглашение (?start=join_<code>), чтобы клиенты не
    # собирали её сами из username бота.
    invite_link: str = ""
    posting_policy: str
    is_owner: bool
    can_post: bool
    # Режим расписания и чётность ИДУЩЕЙ недели: бот и будущий Mini App видят
    # их сразу, без отдельного запроса. None — режим "weekly" (чётности нет).
    schedule_mode: str = "weekly"
    current_week_parity: str | None = None
    # Флаги расписания: боту нужен один запрос /groups/me, чтобы понять, есть
    # ли общее расписание и ведёт ли участник своё (для кнопок копии/сброса).
    has_group_schedule: bool = False
    has_personal_schedule: bool = False


class JoinGroupRequest(BaseModel):
    telegram_user_id: int | None = None
    full_name: str | None = None
    invite_code: str


class LeaveGroupRequest(BaseModel):
    telegram_user_id: int | None = None


class RegisterUserRequest(BaseModel):
    telegram_user_id: int | None = None
    full_name: str | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int
    full_name: str | None
    # Пользователь может существовать вне группы: group_id бывает None.
    group_id: int | None
    can_post: bool
    created_at: datetime


class MemberOut(BaseModel):
    """Участник группы глазами владельца (для управления правами из бота).

    can_post — фактическая возможность публиковать: у владельца она есть всегда,
    даже если его собственный флаг сброшен.
    """

    telegram_user_id: int
    full_name: str | None
    is_owner: bool
    can_post: bool


class SetMemberPermissionRequest(BaseModel):
    requester_telegram_user_id: int | None = None
    target_telegram_user_id: int
    can_post: bool


class SetPolicyRequest(BaseModel):
    requester_telegram_user_id: int | None = None
    policy: str


class SubjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    group_id: int
    name: str
    created_at: datetime


# Режим расписания группы: каждую неделю или по чётности недель.
ScheduleMode = Literal["weekly", "biweekly"]
# Чётность недели: "odd" — нечётная, "even" — чётная.
WeekParity = Literal["odd", "even"]
# Тип недели, в которую стоит слот расписания: каждую, только нечётную,
# только чётную. В режиме "weekly" осмысленно только "every".
WeekType = Literal["every", "odd", "even"]

# Что показывать при чтении расписания: действующее у участника (личное →
# общее → пусто), только общее или только личное.
ScheduleScope = Literal["effective", "group", "personal"]
# Какую область менять/импортировать: общее расписание группы (только
# владелец) или личное расписание участника (любой участник).
ScheduleEditScope = Literal["group", "personal"]


class ScheduleEntryCreateRequest(BaseModel):
    """Добавить предмет в расписание дня.

    scope="group" — общего расписания группы, только владелец (дефолт для
    обратной совместимости). scope="personal" — своего личного расписания,
    любой участник.
    """

    telegram_user_id: int | None = None
    # 0 = понедельник … 6 = воскресенье: диапазон проверяется схемой (422),
    # а не констрейнтом БД — валидация живёт в сервисном слое.
    weekday: int = Field(ge=0, le=6)
    subject: str
    # По умолчанию "every": старый payload без поля продолжает работать.
    week_type: WeekType = "every"
    scope: ScheduleEditScope = "group"


class ScheduleEntryDeleteRequest(BaseModel):
    telegram_user_id: int | None = None
    entry_id: int
    scope: ScheduleEditScope = "group"


class ScheduleEntryOut(BaseModel):
    """Слот расписания: предмет отдаётся строкой, как в HomeworkOut."""

    id: int
    weekday: int
    subject: str
    # Тип недели отдаётся всегда (даже "every"), чтобы у бота не было развилки.
    week_type: str = "every"


class ScheduleModeUpdateRequest(BaseModel):
    """Переключение режима расписания группы. Доступно только владельцу."""

    telegram_user_id: int | None = None
    schedule_mode: ScheduleMode
    # «Какая неделя идёт сейчас» — нужно только при первом включении biweekly:
    # якорь чётности из этого значения ставит CRUD.
    current_week_parity: WeekParity | None = None


class ScheduleModeOut(BaseModel):
    """Текущий режим расписания и чётность идущей недели.

    current_week_parity=None для "weekly" и для "biweekly" без якоря:
    в еженедельном режиме чётности в модели нет.
    """

    schedule_mode: str
    current_week_parity: str | None = None


class PersonalScheduleRequest(BaseModel):
    """Копирование/сброс личного расписания участника."""

    telegram_user_id: int | None = None


class ScheduleDraftRequest(BaseModel):
    """Черновой разбор расписания из текста или файла. В БД ничего не пишет.

    Ровно один из источников: raw_text (текст/таблица текстом) либо
    file_base64 (+ filename/mime_type). JSON+base64 выбран вместо multipart,
    потому что python-multipart в проекте нет, а контракт должен быть
    одинаковым для бота и будущего Mini App.
    """

    telegram_user_id: int | None = None
    scope: ScheduleEditScope = "group"
    raw_text: str | None = None
    file_base64: str | None = None
    filename: str | None = None
    mime_type: str | None = None


class ScheduleDraftSlotOut(BaseModel):
    """Распознанный слот в черновике: is_new_subject — предмет новый для группы."""

    weekday: int
    subject: str
    week_type: str
    is_new_subject: bool


class ScheduleDraftOut(BaseModel):
    slots: list[ScheduleDraftSlotOut]
    # Новые предметы в порядке первого появления (без повторов).
    new_subjects: list[str]
    schedule_mode: str


class ScheduleBulkSlotIn(BaseModel):
    weekday: int = Field(..., ge=0, le=6)
    subject: str
    week_type: WeekType = "every"


class ScheduleBulkSaveRequest(BaseModel):
    """Массовое сохранение (подтверждение импорта).

    replace=True заменяет содержимое ТОЛЬКО выбранной области: личный импорт
    не стирает общее расписание и наоборот.
    """

    telegram_user_id: int | None = None
    scope: ScheduleEditScope = "group"
    replace: bool = False
    slots: list[ScheduleBulkSlotIn]


# Вложения к заданию: бот присылает Telegram file_id, а не сами файлы —
# они остаются в Telegram, бэкенд хранит только ссылку на них.
AttachmentFileType = Literal["photo", "document"]
# Набор допустимых типов выводится из Literal, чтобы схема и константа
# не разъехались при добавлении нового типа.
ALLOWED_ATTACHMENT_TYPES = set(get_args(AttachmentFileType))
# Сколько файлов принимаем к одному заданию.
MAX_ATTACHMENTS_PER_HOMEWORK = 5


class AttachmentCreate(BaseModel):
    """Вложение, приложенное к подтверждаемому заданию."""

    telegram_file_id: str
    file_type: AttachmentFileType

    @field_validator("telegram_file_id")
    @classmethod
    def _file_id_not_blank(cls, value: str) -> str:
        """Пустой file_id — не вложение: отсекаем и пробелы по краям."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("telegram_file_id must not be blank")
        return stripped


class AttachmentOut(BaseModel):
    """Вложение в ответе API. file_type строкой — расширяемо без ломки схемы."""

    id: int
    telegram_file_id: str
    file_type: str


class HomeworkDraftRequest(BaseModel):
    """Черновой разбор сообщения: пользователь ещё не подтвердил задание."""

    telegram_user_id: int | None = None
    raw_text: str
    clarifications: list[str] = []


class HomeworkDraftOut(BaseModel):
    """Результат разбора. Это черновик: в БД по нему ничего не записано."""

    subject: str | None
    description: str | None
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None
    is_duplicate: bool = False
    # id существующего задания, если черновик — его дубликат. Нужен, чтобы
    # подтверждение вернуло существующую запись, а не создало вторую.
    duplicate_of_id: int | None = None
    duplicate_description: str | None = None
    # True, если срок подставлен кодом по расписанию группы, а не взят из
    # сообщения пользователя (тогда бот должен объяснить, откуда дата).
    deadline_from_schedule: bool = False


class HomeworkConfirmRequest(BaseModel):
    """Подтверждённый черновик: сохраняем как есть, LLM не вызывается."""

    telegram_user_id: int | None = None
    raw_text: str
    subject: str | None
    description: str | None
    deadline: date | None
    duplicate_of_id: int | None = None
    # True — срок в deadline посчитан по расписанию (черновик так его и вернул).
    # Флаг едет обратно в confirm, чтобы сохранённое задание продолжало
    # пересчитывать срок от даты создания для каждого участника, а не замерло
    # на дате подтверждения. Явный срок пользователя — всегда False.
    deadline_from_schedule: bool = False
    # Вложения, приложенные к сообщению в боте. Пустой список — обычный случай.
    # Лимит проверяется схемой (422), а не в роутере: запись не трогается вовсе.
    attachments: list[AttachmentCreate] = Field(
        default_factory=list, max_length=MAX_ATTACHMENTS_PER_HOMEWORK
    )


class HomeworkOut(BaseModel):
    id: int
    subject: str | None
    description: str | None
    deadline: date | None
    needs_clarification: bool
    clarification_question: str | None
    created_at: datetime
    completed_by: list[int]
    is_duplicate: bool = False
    # True — срок посчитан по активному расписанию запрашивающего (личное →
    # общее), а не взят из строки БД. У разных участников дата может отличаться.
    deadline_from_schedule: bool = False
    # По умолчанию пусто: старые клиенты/тесты получают прежний контракт.
    attachments: list[AttachmentOut] = []
