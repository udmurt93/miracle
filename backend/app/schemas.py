from __future__ import annotations

from datetime import date, datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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


class TelegramDevAuthRequest(BaseModel):
    """Локальный вход без Telegram: только когда WEBAPP_DEV_MODE=true.

    Нужен, чтобы открывать Mini App в обычном браузере (`/app?dev_user_id=1001`)
    без VPN и живой подписи initData. В продакшене эндпоинт отвечает 404.
    """

    telegram_user_id: int
    username: str | None = None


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

    lesson_number/lesson_time/room/teacher (Шаг 22.1) — необязательные детали
    пары. Без них payload прежний: клиенты, которые их не присылают, работают
    как раньше.
    """

    telegram_user_id: int | None = None
    # 0 = понедельник … 6 = воскресенье: диапазон проверяется схемой (422),
    # а не констрейнтом БД — валидация живёт в сервисном слое.
    weekday: int = Field(ge=0, le=6)
    subject: str
    # По умолчанию "every": старый payload без поля продолжает работать.
    week_type: WeekType = "every"
    # Номер пары в дне (1..20). Вне диапазона — 422, а не «странный слот».
    lesson_number: int | None = Field(default=None, ge=1, le=20)
    lesson_time: str | None = Field(default=None, max_length=50)
    room: str | None = Field(default=None, max_length=100)
    teacher: str | None = Field(default=None, max_length=150)
    scope: ScheduleEditScope = "group"


class ScheduleEntryDeleteRequest(BaseModel):
    telegram_user_id: int | None = None
    entry_id: int
    scope: ScheduleEditScope = "group"


class ScheduleEntryOut(BaseModel):
    """Слот расписания: предмет отдаётся строкой, как в HomeworkOut.

    Детали пары (Шаг 22.1) необязательны и отдаются как есть: None значит
    «в исходном расписании этого не было», а не «пустая строка».
    """

    id: int
    weekday: int
    subject: str
    # Тип недели отдаётся всегда (даже "every"), чтобы у бота не было развилки.
    week_type: str = "every"
    lesson_number: int | None = None
    lesson_time: str | None = None
    room: str | None = None
    teacher: str | None = None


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


# Сколько файлов расписания принимаем в одном черновике (Шаг 22.1).
# Расписание вуза часто приходит частями: будни и суббота, чётная и нечётная
# неделя, несколько фото листов. Лимит защищает и запрос, и промпт.
MAX_SCHEDULE_DRAFT_FILES = 10


class ScheduleDraftFile(BaseModel):
    """Один файл расписания в черновике: фото или таблица в base64.

    filename/mime_type необязательны: тип файла определяется по расширению,
    а если его нет — по mime (так Telegram присылает документы без имени).
    """

    file_base64: str
    filename: str | None = None
    mime_type: str | None = None


class ScheduleDraftRequest(BaseModel):
    """Черновой разбор расписания из текста и/или файлов. В БД ничего не пишет.

    Источники можно комбинировать (Шаг 22.1): raw_text и/или files — все части
    считаются ОДНИМ расписанием и уходят в модель одним запросом. Старые поля
    file_base64/filename/mime_type сохранены для обратной совместимости: один
    файл обрабатывается ровно так же, как список из одного файла.

    JSON+base64 выбран вместо multipart, потому что python-multipart в проекте
    нет, а контракт должен быть одинаковым для бота и Mini App.
    """

    telegram_user_id: int | None = None
    scope: ScheduleEditScope = "group"
    # Быстрое заполнение одного дня (Шаг 19): пользователь уже выбрал день в
    # боте, поэтому день недели принудительно выставляется кодом после разбора,
    # а не берётся из вольного текста (модель могла его не упомянуть).
    fixed_weekday: int | None = Field(default=None, ge=0, le=6)
    raw_text: str | None = None
    # Legacy-одиночный файл: обрабатывается как files из одного элемента.
    file_base64: str | None = None
    filename: str | None = None
    mime_type: str | None = None
    # Несколько файлов одного расписания. Лимит проверяет роутер (400), а не
    # схема: клиенту нужен понятный ответ, а не 422 от валидатора.
    files: list[ScheduleDraftFile] | None = None


class ScheduleDraftSlotOut(BaseModel):
    """Распознанный слот в черновике: is_new_subject — предмет новый для группы.

    Детали пары (Шаг 22.1) отдаются как распознала модель: None — данных в
    исходнике не было.
    """

    weekday: int
    subject: str
    week_type: str
    is_new_subject: bool
    lesson_number: int | None = None
    lesson_time: str | None = None
    room: str | None = None
    teacher: str | None = None


class ScheduleDraftOut(BaseModel):
    slots: list[ScheduleDraftSlotOut]
    # Новые предметы в порядке первого появления (без повторов).
    new_subjects: list[str]
    schedule_mode: str


class ScheduleBulkSlotIn(BaseModel):
    """Один слот массового сохранения.

    Детали пары необязательны: импорт из старого клиента (только день и
    предмет) продолжает работать. Повтор предмета в тот же день разрешён.
    """

    weekday: int = Field(..., ge=0, le=6)
    subject: str
    week_type: WeekType = "every"
    lesson_number: int | None = Field(default=None, ge=1, le=20)
    lesson_time: str | None = Field(default=None, max_length=50)
    room: str | None = Field(default=None, max_length=100)
    teacher: str | None = Field(default=None, max_length=150)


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

# Область домашнего задания: общее для всей группы или личное участника.
# Дефолт "group" сохраняет прежний контракт клиентов, которые поле не знают.
HomeworkScope = Literal["group", "personal"]


class AttachmentCreate(BaseModel):
    """Вложение, приложенное к подтверждаемому заданию.

    Два способа задать файл:
    - `telegram_file_id` — файл уже в Telegram (бот приложил его к сообщению);
    - `file_base64` (+ `filename`/`mime_type`) — файл загружен через Mini App
      или HTTP и будет сохранён на сервере.
    Нужен хотя бы один из них; оба одновременно допустимы (гибрид: бот
    скачал файл, но оставил и ссылку на Telegram).
    """

    telegram_file_id: str | None = None
    file_type: AttachmentFileType | None = None
    file_base64: str | None = None
    filename: str | None = None
    mime_type: str | None = None

    @field_validator("telegram_file_id")
    @classmethod
    def _file_id_not_blank(cls, value: str | None) -> str | None:
        """Пустой file_id — не вложение: отсекаем и пробелы по краям."""
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("file_base64")
    @classmethod
    def _base64_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def _has_a_source(self) -> "AttachmentCreate":
        """Хотя бы один источник файла: file_id или base64."""
        if self.telegram_file_id is None and self.file_base64 is None:
            raise ValueError(
                "Attachment must contain telegram_file_id or file_base64"
            )
        return self


class AttachmentOut(BaseModel):
    """Вложение в ответе API. file_type строкой — расширяемо без ломки схемы."""

    id: int
    telegram_file_id: str | None = None
    file_type: str
    # Поля серверного хранилища. None — вложение живёт только в Telegram.
    mime_type: str | None = None
    file_size: int | None = None
    # Готовая ссылка на скачивание; None, если файла на сервере нет.
    download_url: str | None = None


class AttachmentAddRequest(AttachmentCreate):
    """POST /homework/{id}/attachments: вложение + legacy-авторизация бота.

    Отдельная схема, а не поле в AttachmentCreate: внутри подтверждения ДЗ
    `telegram_user_id` уже есть на уровне запроса, дублировать его в каждом
    вложении не нужно.
    """

    telegram_user_id: int | None = None


class HomeworkDraftRequest(BaseModel):
    """Черновой разбор сообщения: пользователь ещё не подтвердил задание."""

    telegram_user_id: int | None = None
    raw_text: str
    clarifications: list[str] = []
    # scope="personal" — черновик личного задания: доступен любому участнику
    # группы, даже без права публикации. scope="group" — прежняя проверка.
    scope: HomeworkScope = "group"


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
    # scope="personal" — сохранить как ЛИЧНОЕ задание этого участника (право
    # публикации не требуется); "group" — прежнее поведение с проверкой прав.
    scope: HomeworkScope = "group"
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
    # True — ЛИЧНОЕ задание участника (personal_user_id IS NOT NULL). Такое
    # задание видит только владелец; для остальных его как будто нет.
    is_personal: bool = False
    # Может ли ТЕКУЩИЙ запрашивающий править/удалять это задание. Считается
    # на бэкенде, чтобы бот и Mini App не дублировали матрицу прав.
    can_edit: bool = False
    # По умолчанию пусто: старые клиенты/тесты получают прежний контракт.
    attachments: list[AttachmentOut] = []


class HomeworkUpdateRequest(BaseModel):
    """Частичное обновление задания (PATCH /homework/{id}).

    Все поля необязательны; важно не значение, а факт передачи — роутер
    смотрит `model_fields_set`, поэтому явный `null` отличается от «не
    трогали» (например, `deadline: null` снимает срок, а его отсутствие
    оставляет прежний).

    subject: непустая строка → предмет создаётся/находится; пустая строка
    или null → предмет снимается.
    description: пустая/пробельная строка — ошибка валидации (422), а не
    «пустое описание».
    deadline_from_schedule=True пересчитывает срок по расписанию и важнее
    явного deadline.
    """

    subject: str | None = None
    description: str | None = None
    deadline: date | None = None
    deadline_from_schedule: bool | None = None

    @field_validator("description")
    @classmethod
    def _description_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("description must not be blank")
        return stripped

    @field_validator("subject")
    @classmethod
    def _subject_stripped(cls, value: str | None) -> str | None:
        # Пустая строка остаётся пустой и трактуется как «снять предмет».
        return value.strip() if value is not None else None
