from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CreateGroupRequest(BaseModel):
    # None допустим только вместе с Bearer-токеном Mini App; бот, как и
    # раньше, передаёт id явно. vk_user_id — альтернатива для VK-бота.
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    full_name: str | None = Field(default=None, max_length=150)
    # Название группы (Шаг 27.3): VK-бот спрашивает его при создании.
    # None — безымянная группа, как у Telegram-бота до этого шага.
    name: str | None = Field(default=None, max_length=200)


class TelegramAuthRequest(BaseModel):
    """initData, который Mini App получает от Telegram при открытии."""

    init_data: str


class VkAuthRequest(BaseModel):
    """Launch params VK Mini App (query string с подписью `sign`).

    first_name/username необязательны: VK не отдаёт username, а имя можно
    прислать из VK Bridge, чтобы профиль сразу был заполнен.
    """

    launch_params: str
    first_name: str | None = Field(default=None, max_length=150)
    username: str | None = Field(default=None, max_length=100)


class TelegramAuthOut(BaseModel):
    """Ответ Bearer-входа. Ровно один из platform id заполнен.

    Контракт прежний для Telegram (telegram_user_id), для VK добавлен
    vk_user_id: telegram_user_id в этом случае None.
    """

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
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
    # Название группы; None — безымянная (Telegram-бот её не запрашивает).
    name: str | None = None
    invite_code: str
    # Готовая ссылка-приглашение в Telegram-бота (?start=join_<code>), чтобы
    # клиенты не собирали её сами из username бота.
    invite_link: str = ""
    # Ссылка приглашения в VK-бота (vk.com/write-<group_id>?ref=join_<code>);
    # пустая, если VK_GROUP_ID не задан. Mini App показывает её вместо Telegram.
    vk_invite_link: str = ""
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
    vk_user_id: int | None = None
    full_name: str | None = Field(default=None, max_length=150)
    invite_code: str = Field(max_length=64)


class LeaveGroupRequest(BaseModel):
    telegram_user_id: int | None = None
    vk_user_id: int | None = None


class RegenerateInviteCodeRequest(BaseModel):
    """Владелец просит новый инвайт-код (старый перестаёт работать)."""

    telegram_user_id: int | None = None
    vk_user_id: int | None = None


class RegisterUserRequest(BaseModel):
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    full_name: str | None = Field(default=None, max_length=150)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    full_name: str | None
    # Имя и @username из Telegram (без ведущего "@").
    first_name: str | None = None
    username: str | None = None
    # Пользователь может существовать вне группы: group_id бывает None.
    group_id: int | None
    can_post: bool
    created_at: datetime


class MemberOut(BaseModel):
    """Участник группы глазами владельца (для управления правами из бота).

    can_post — фактическая возможность публиковать: у владельца она есть всегда,
    даже если его собственный флаг сброшен.
    """

    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    full_name: str | None
    first_name: str | None = None
    username: str | None = None
    is_owner: bool
    can_post: bool


class UserProfileUpdateRequest(BaseModel):
    """PATCH /users/me: имя и @username текущего пользователя.

    Переданные поля обновляются (по model_fields_set), пустая строка
    нормализуется в None, ведущий "@" у username снимается.
    """

    first_name: str | None = Field(default=None, max_length=150)
    username: str | None = Field(default=None, max_length=100)


class UserProfileOut(BaseModel):
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    first_name: str | None = None
    username: str | None = None


class SetMemberPermissionRequest(BaseModel):
    requester_telegram_user_id: int | None = None
    requester_vk_user_id: int | None = None
    target_telegram_user_id: int | None = None
    target_vk_user_id: int | None = None
    can_post: bool


class SetPolicyRequest(BaseModel):
    requester_telegram_user_id: int | None = None
    requester_vk_user_id: int | None = None
    policy: str


class RemoveMemberRequest(BaseModel):
    """Владелец удаляет участника из группы."""

    requester_telegram_user_id: int | None = None
    requester_vk_user_id: int | None = None
    target_telegram_user_id: int | None = None
    target_vk_user_id: int | None = None


class TransferOwnerRequest(BaseModel):
    """Владелец передаёт группу выбранному участнику."""

    requester_telegram_user_id: int | None = None
    requester_vk_user_id: int | None = None
    target_telegram_user_id: int | None = None
    target_vk_user_id: int | None = None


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
    vk_user_id: int | None = None
    # 0 = понедельник … 6 = воскресенье: диапазон проверяется схемой (422),
    # а не констрейнтом БД — валидация живёт в сервисном слое.
    weekday: int = Field(ge=0, le=6)
    subject: str = Field(max_length=150)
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
    vk_user_id: int | None = None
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
    vk_user_id: int | None = None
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
    vk_user_id: int | None = None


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
    vk_user_id: int | None = None
    scope: ScheduleEditScope = "group"
    # Быстрое заполнение одного дня (Шаг 19): пользователь уже выбрал день в
    # боте, поэтому день недели принудительно выставляется кодом после разбора,
    # а не берётся из вольного текста (модель могла его не упомянуть).
    fixed_weekday: int | None = Field(default=None, ge=0, le=6)
    raw_text: str | None = Field(default=None, max_length=8000)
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
    subject: str = Field(max_length=150)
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
    vk_user_id: int | None = None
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
    vk_user_id: int | None = None


class HomeworkDraftRequest(BaseModel):
    """Черновой разбор сообщения: пользователь ещё не подтвердил задание."""

    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    raw_text: str = Field(max_length=8000)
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
    vk_user_id: int | None = None
    raw_text: str = Field(max_length=8000)
    subject: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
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
    # Выполнено ли задание ТЕКУЩИМ запрашивающим. Раньше клиенты вычисляли
    # это по completed_by (там только Telegram id), из-за чего VK-бот не мог
    # показать отметку. Флаг одинаково работает на обеих платформах.
    completed: bool = False
    # Срок прошёл больше ARCHIVED_GRACE_DAYS дней назад. Считается по
    # действующему сроку (включая срок по расписанию), чтобы клиент мог
    # показать настоящий архив, а не просто «все задания».
    is_archived: bool = False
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

    subject: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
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


# --- Правка ДЗ через LLM: текст → patch → preview (Шаг 29.6a) ---


class HomeworkEditDraftRequest(BaseModel):
    """Свободный текст правки существующего задания.

    В БД по этому запросу ничего не пишется: ответ — только preview.
    """

    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    raw_text: str = Field(max_length=8000)
    clarifications: list[str] = []


class HomeworkEditFieldOut(BaseModel):
    """Одно изменённое поле для preview «было → станет».

    Тип before/after зависит от поля: subject/description — строки, deadline —
    ISO-строка или None, deadline_from_schedule — bool. Срок «по расписанию» не
    превращается в выдуманную дату: у deadline тогда None, а сам признак едет
    отдельным полем deadline_from_schedule.
    """

    field: Literal["subject", "description", "deadline", "deadline_from_schedule"]
    before: str | bool | None
    after: str | bool | None


class HomeworkEditDraftOut(BaseModel):
    """Результат LLM-правки: применять его можно только через PATCH."""

    homework_id: int
    # Только реально изменившиеся поля; пусто при needs_clarification=true.
    fields: list[HomeworkEditFieldOut] = []
    has_changes: bool = False
    needs_clarification: bool = False
    # Ровно один вопрос, если просьба неоднозначна; иначе None.
    clarification_question: str | None = None


# --- Гибкие уведомления о дедлайнах (Шаг 24.1) ---

# Ежедневные напоминания начинаются за N дней до сдачи: 0 — в день сдачи,
# 30 — за месяц. В этом окне сводка приходит каждый день.
MIN_LEAD_DAYS = 0
MAX_LEAD_DAYS = 30

# Смещение часового пояса от UTC в минутах: -12:00 … +14:00.
MIN_TIMEZONE_OFFSET_MINUTES = -720
MAX_TIMEZONE_OFFSET_MINUTES = 840

# "HH:MM" строго два разряда: "9:00" — невалидно, "09:00" — валидно.
_NOTIFY_TIME_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def parse_notify_time(value: str) -> str:
    """Проверить "HH:MM" (00..23, 00..59) и вернуть нормализованную строку."""
    if not isinstance(value, str) or not _NOTIFY_TIME_PATTERN.match(value):
        raise ValueError('notify_time must be in "HH:MM" format (00:00..23:59)')
    return value


class NotificationSettingsOut(BaseModel):
    """Действующие настройки напоминаний пользователя."""

    enabled: bool
    notify_time: str
    # За сколько дней до сдачи начинать ежедневные напоминания.
    lead_days: int
    include_overdue: bool
    timezone_offset_minutes: int
    timezone_is_manual: bool


class NotificationSettingsUpdateRequest(BaseModel):
    """Частичное обновление настроек (PATCH): важны поля из model_fields_set.

    `timezone_offset_minutes` — ручная установка пояса: если `timezone_is_manual`
    не передан явно, флаг становится True. `auto_timezone_offset_minutes` —
    автосинхронизация из Mini App: применяется только к пользователям без
    ручного пояса и никогда не включает флаг ручного режима.
    """

    enabled: bool | None = None
    notify_time: str | None = None
    lead_days: int | None = Field(
        default=None, ge=MIN_LEAD_DAYS, le=MAX_LEAD_DAYS
    )
    include_overdue: bool | None = None
    timezone_offset_minutes: int | None = Field(
        default=None,
        ge=MIN_TIMEZONE_OFFSET_MINUTES,
        le=MAX_TIMEZONE_OFFSET_MINUTES,
    )
    timezone_is_manual: bool | None = None
    auto_timezone_offset_minutes: int | None = Field(
        default=None,
        ge=MIN_TIMEZONE_OFFSET_MINUTES,
        le=MAX_TIMEZONE_OFFSET_MINUTES,
    )

    @field_validator("notify_time")
    @classmethod
    def _notify_time_valid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return parse_notify_time(value)


class NotificationHomeworkOut(BaseModel):
    """Задание в готовой сводке для планировщика/бота."""

    id: int
    subject: str | None
    description: str
    deadline: date
    is_personal: bool
    attachments_count: int


class NotificationBucketOut(BaseModel):
    """Корзина «за N дней»: target_date = trigger_date + N."""

    days_before: int
    target_date: date
    items: list[NotificationHomeworkOut]


class DueNotificationOut(BaseModel):
    """Сводка одному пользователю за конкретную локальную дату."""

    user_id: int
    telegram_user_id: int | None = None
    vk_user_id: int | None = None
    local_date: date
    timezone_offset_minutes: int
    lead_days: int = 1
    overdue: list[NotificationHomeworkOut]
    upcoming: list[NotificationBucketOut]


class NotificationMarkSentRequest(BaseModel):
    """Отметка «сводка за local_date доставлена» (защита от дублей)."""

    user_id: int
    local_date: date
