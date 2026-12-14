"""Клавиатуры бота: инлайн-кнопки и постоянное нижнее меню."""

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from bot.config import settings as bot_settings

from bot.formatting import (
    ADD_PREVIEW_CANCEL_CALLBACK,
    ADD_PREVIEW_CLARIFY_CALLBACK,
    ADD_PREVIEW_CONFIRM_CALLBACK,
    ADD_PREVIEW_DUPLICATE_FORCE_CALLBACK,
    ADD_PREVIEW_DUPLICATE_SKIP_CALLBACK,
    ADD_MANUAL_DEADLINE_CALLBACK,
    ADD_MANUAL_DEADLINE_NONE_CALLBACK,
    ADD_MANUAL_DESCRIPTION_CALLBACK,
    ADD_MANUAL_SUBJECT_CALLBACK,
    NOTIFICATION_TIME_PRESETS,
    NOTIFICATION_TIMEZONE_OFFSETS,
    SCOPE_TOGGLE_CALLBACK,
    SCOPE_TOGGLE_TO_GROUP_TEXT,
    SCOPE_TOGGLE_TO_PERSONAL_TEXT,
    SCHEDULE_ENABLE_BIWEEKLY_CALLBACK,
    SCHEDULE_ENABLE_WEEKLY_CALLBACK,
    SCHEDULE_NAV_LABELS,
    SCHEDULE_NAV_ROWS,
    SCHEDULE_NAV_TODAY,
    SCHEDULE_WEEK_EMPTY_TEXT,
    SCHEDULE_WEEK_EVEN_HEADER,
    SCHEDULE_WEEK_EVERY_HEADER,
    SCHEDULE_WEEK_ODD_HEADER,
    format_timezone_label,
    normalize_schedule_view,
    SCHEDULE_OPEN_BUTTON_TEXT,
    SCHEDULE_OPEN_CALLBACK,
    SCHEDULE_SETUP_BUTTON_TEXT,
    SCHEDULE_SETUP_CALLBACK,
    SCHEDULE_BACK_CALLBACK,
    WEEKDAY_SHORT_NAMES,
    WEEK_TYPE_EVEN,
    WEEK_TYPE_EVERY,
    WEEK_TYPE_ODD,
)

# Постоянная нижняя клавиатура (Шаг 19): разделы бота вместо слэш-команд.
# Тексты кнопок — единственный контракт с хендлерами: по ним фильтруется
# сообщение, поэтому они вынесены в константы, а не рассыпаны по коду.
# С шага 29.2 подписи разделов общие с VK-ботом (`bot_shared.labels`).
from bot_shared.labels import (
    BTN_ADD_LESSON,
    BTN_ADD_CONFIRM,
    BTN_APPEND,
    BTN_BACK,
    BTN_CANCEL,
    BTN_CLARIFY,
    BTN_CONFIRM,
    BTN_COPY_FROM_GROUP,
    BTN_CREATE_GROUP,
    BTN_CREATE_OWN,
    BTN_DELETE_CONFIRM,
    BTN_DISCARD_CONFIRM,
    BTN_DUPLICATE_FORCE,
    BTN_DUPLICATE_SKIP,
    BTN_EDIT_LESSONS,
    BTN_FILL_DAY,
    BTN_GROUP,
    BTN_HOMEWORK,
    BTN_IMPORT,
    BTN_IMPORT_SAVE,
    BTN_JOIN_BY_CODE,
    BTN_LEAVE_GROUP,
    BTN_MANUAL_DEADLINE,
    BTN_MANUAL_DESCRIPTION,
    BTN_MANUAL_NO_DEADLINE,
    BTN_MANUAL_SUBJECT,
    BTN_MEMBERS,
    BTN_MODE_BIWEEKLY,
    BTN_MODE_PARITY,
    BTN_MODE_WEEKLY,
    BTN_NOTIFICATIONS,
    BTN_OPEN_HOMEWORK,
    BTN_PARITY_EVEN,
    BTN_PARITY_ODD,
    BTN_QR,
    BTN_REPLACE_ALL,
    BTN_RESET,
    BTN_SCHEDULE,
    BTN_SCOPE_GROUP,
    BTN_SCOPE_PERSONAL,
    BTN_SEARCH,
    BTN_SETTINGS,
    BTN_YES_LEAVE,
    BTN_YES_REPLACE,
    BTN_YES_RESET,
)

MAIN_MENU_BUTTONS = frozenset({BTN_HOMEWORK, BTN_SCHEDULE, BTN_SEARCH, BTN_GROUP})

# --- Уведомления о дедлайнах (Шаг 24.2a) ---
# Callback-префиксы отдельные (`notif:`), чтобы не пересекаться с заданиями.
NOTIF_OPEN_CALLBACK = "notif:open"
NOTIF_OPEN_LIST_CALLBACK = "notif:open_list"
NOTIF_TOGGLE_ENABLED_CALLBACK = "notif:toggle_enabled"
NOTIF_TOGGLE_OVERDUE_CALLBACK = "notif:toggle_overdue"
NOTIF_TIME_CALLBACK = "notif:time"
NOTIF_LEAD_DAYS_CALLBACK = "notif:lead_days"
NOTIF_TIME_CUSTOM_CALLBACK = "notif:time_custom"
NOTIF_TZ_CALLBACK = "notif:tz"
NOTIF_DAY_CALLBACK_PREFIX = "notif:day:"
NOTIF_SET_TZ_CALLBACK_PREFIX = "notif:set_tz:"

NOTIF_OPEN_BUTTON_TEXT = "🔔 Уведомления"
NOTIF_SETTINGS_BUTTON_TEXT = "🔔 Настройки"
NOTIF_OPEN_LIST_BUTTON_TEXT = "📋 Открыть задания"
NOTIF_TIME_CUSTOM_BUTTON_TEXT = "✏️ Ввести вручную"
NOTIF_CANCEL_BUTTON_TEXT = "❌ Отмена"
NOTIF_BACK_BUTTON_TEXT = "◀️ Назад"
NOTIF_DAYS_BEFORE = (0, 1, 2, 3, 7)
NOTIF_DAY_BUTTON_LABELS = {
    0: "В день сдачи",
    1: "За 1 день",
    2: "За 2 дня",
    3: "За 3 дня",
    7: "За неделю",
}



def main_menu_keyboard() -> ReplyKeyboardMarkup:
    """Постоянное нижнее меню 2×2: задания, расписание, поиск, группа.

    `is_persistent=True` держит клавиатуру открытой в Telegram, а
    `resize_keyboard=True` не растягивает её на пол-экрана.
    """
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_HOMEWORK), KeyboardButton(text=BTN_SCHEDULE)],
            [KeyboardButton(text=BTN_SEARCH), KeyboardButton(text=BTN_GROUP)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def webapp_keyboard() -> InlineKeyboardMarkup | None:
    """Inline-кнопка открытия Mini App.

    Только при настроенном WEBAPP_URL, начинающемся с https:// — Telegram
    отклоняет http-адреса. Пустой URL возвращает None: вызывающий код не
    добавляет ни строки, и старые тесты/поведение бота не меняются.
    """
    url = (bot_settings.webapp_url or "").strip()
    if not url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📱 Открыть приложение",
                    web_app=WebAppInfo(url=url),
                )
            ]
        ]
    )


def onboarding_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура онбординга: создать группу или присоединиться по коду."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_CREATE_GROUP,
                    callback_data="onboarding:create",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_JOIN_BY_CODE,
                    callback_data="onboarding:join",
                )
            ],
        ]
    )


def onboarding_create_keyboard() -> InlineKeyboardMarkup:
    """Подтверждение создания группы (`onboarding.create`, раздел 10.2)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_CREATE_GROUP,
                    callback_data="onboarding:create:confirm",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="onboarding:create:cancel",
                )
            ],
        ]
    )


def onboarding_join_keyboard() -> InlineKeyboardMarkup:
    """Отмена ввода кода возвращает в `onboarding.start` (раздел 10.3)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="onboarding:join:cancel",
                )
            ]
        ]
    )


def group_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура статуса группы: QR-код приглашения."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📱 QR-код приглашения",
                    callback_data="grp:qr",
                )
            ],
        ]
    )


def group_back_keyboard() -> InlineKeyboardMarkup:
    """Подэкран группы: единственная кнопка «Назад» к карточке группы."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=BTN_BACK, callback_data="grp:back")]
        ]
    )


def group_screen_keyboard(is_owner: bool = False) -> InlineKeyboardMarkup:
    """Кнопки корневой карточки «👥 Группа» (Шаг 29.3).

    Участники, QR и уведомления — всем; настройки — владельцу вместо выхода.
    Выход участника — здесь, выход владельца — только в настройках.
    """
    rows = [
        [
            InlineKeyboardButton(text=BTN_MEMBERS, callback_data="grp:members"),
        ],
        [
            InlineKeyboardButton(text=BTN_QR, callback_data="grp:qr"),
            InlineKeyboardButton(
                text=BTN_NOTIFICATIONS,
                callback_data=NOTIF_OPEN_CALLBACK,
            ),
        ],
    ]
    if is_owner:
        rows.append(
            [
                InlineKeyboardButton(
                    text=BTN_SETTINGS,
                    callback_data="grp:settings",
                )
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(
                    text=BTN_LEAVE_GROUP,
                    callback_data="grp:leave",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def leave_confirmation_keyboard() -> InlineKeyboardMarkup:
    """Модальное подтверждение выхода: только «Да, выйти» и «Отмена»."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_YES_LEAVE,
                    callback_data="leave:confirm",
                ),
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="leave:cancel",
                ),
            ]
        ]
    )


def homework_confirmation_keyboard(
    is_duplicate: bool = False,
    *,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> InlineKeyboardMarkup:
    """Клавиатура подтверждения черновика ДЗ.

    Для дубликата набор другой: пользователь явно выбирает, пропустить
    существующее задание или всё равно добавить новое.

    `scope`/`can_toggle_scope` (Шаг 23.2): участник с правом публикации видит
    кнопку переключения области («👤 Сделать личным» ↔ «👥 Сделать групповым»).
    Участнику без права переключать нечего — кнопки нет.
    """
    toggle_rows: list[list[InlineKeyboardButton]] = []
    if can_toggle_scope:
        toggle_text = (
            SCOPE_TOGGLE_TO_GROUP_TEXT
            if scope == "personal"
            else SCOPE_TOGGLE_TO_PERSONAL_TEXT
        )
        toggle_rows.append(
            [
                InlineKeyboardButton(
                    text=toggle_text,
                    callback_data=SCOPE_TOGGLE_CALLBACK,
                )
            ]
        )

    if is_duplicate:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                *toggle_rows,
                [
                    InlineKeyboardButton(
                        text=BTN_DUPLICATE_SKIP,
                        callback_data=ADD_PREVIEW_DUPLICATE_SKIP_CALLBACK,
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text=BTN_DUPLICATE_FORCE,
                        callback_data=ADD_PREVIEW_DUPLICATE_FORCE_CALLBACK,
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text=BTN_CLARIFY,
                        callback_data=ADD_PREVIEW_CLARIFY_CALLBACK,
                    ),
                    InlineKeyboardButton(
                        text=BTN_CANCEL,
                        callback_data=ADD_PREVIEW_CANCEL_CALLBACK,
                    ),
                ],
            ]
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            *toggle_rows,
            [
                InlineKeyboardButton(
                    text=BTN_CONFIRM,
                    callback_data=ADD_PREVIEW_CONFIRM_CALLBACK,
                ),
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=ADD_PREVIEW_CANCEL_CALLBACK,
                ),
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CLARIFY,
                    callback_data=ADD_PREVIEW_CLARIFY_CALLBACK,
                ),
            ],
        ]
    )


def homework_manual_keyboard(
    *,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> InlineKeyboardMarkup:
    """Клавиатура ручного заполнения нового ДЗ (fallback без LLM).

    Пять смысловых кнопок и переключатель области — укладывается в лимит VK
    10 кнопок / 6 рядов. «Описание» обязательно, но кнопку не скрываем:
    пользователь должен видеть, чего не хватает.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if can_toggle_scope:
        toggle_text = (
            SCOPE_TOGGLE_TO_GROUP_TEXT
            if scope == "personal"
            else SCOPE_TOGGLE_TO_PERSONAL_TEXT
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=toggle_text,
                    callback_data=SCOPE_TOGGLE_CALLBACK,
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_MANUAL_SUBJECT,
                callback_data=ADD_MANUAL_SUBJECT_CALLBACK,
            ),
            InlineKeyboardButton(
                text=BTN_MANUAL_DESCRIPTION,
                callback_data=ADD_MANUAL_DESCRIPTION_CALLBACK,
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_MANUAL_DEADLINE,
                callback_data=ADD_MANUAL_DEADLINE_CALLBACK,
            ),
            InlineKeyboardButton(
                text=BTN_MANUAL_NO_DEADLINE,
                callback_data=ADD_MANUAL_DEADLINE_NONE_CALLBACK,
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_CONFIRM,
                callback_data=ADD_PREVIEW_CONFIRM_CALLBACK,
            ),
            InlineKeyboardButton(
                text=BTN_CANCEL,
                callback_data=ADD_PREVIEW_CANCEL_CALLBACK,
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def homework_add_prompt_keyboard() -> InlineKeyboardMarkup:
    """«❌ Отмена» на приглашении прислать задание — выход в список."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=ADD_PREVIEW_CANCEL_CALLBACK,
                )
            ]
        ]
    )


def empty_keyboard() -> InlineKeyboardMarkup:
    """Пустая клавиатура: явно убирает инлайн-кнопки у сообщения.

    Просто не передать `reply_markup` нельзя: aiogram выбрасывает falsy-поля из
    запроса, и Telegram сохраняет прежнюю клавиатуру — кнопки подтверждения
    остались бы висеть на уже обработанном черновике.
    """
    return InlineKeyboardMarkup(inline_keyboard=[])


def _schedule_tab_rows(active: str) -> list[list[InlineKeyboardButton]]:
    """Два ряда вкладок; активная выделена «• ... •» (раздел 6.1)."""
    rows: list[list[InlineKeyboardButton]] = []
    for tab_row in SCHEDULE_NAV_ROWS:
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"• {SCHEDULE_NAV_LABELS[tab]} •"
                        if tab == active
                        else SCHEDULE_NAV_LABELS[tab]
                    ),
                    callback_data=f"sched_view:{tab}",
                )
                for tab in tab_row
            ]
        )
    return rows


def _schedule_scope_row(active: str, scope: str) -> list[InlineKeyboardButton]:
    """Явный переключатель области просмотра (раздел 6.2)."""
    return [
        InlineKeyboardButton(
            text=BTN_SCOPE_GROUP,
            callback_data=f"sched_scope:group:{active}",
        ),
        InlineKeyboardButton(
            text=BTN_SCOPE_PERSONAL,
            callback_data=f"sched_scope:personal:{active}",
        ),
    ]


def schedule_nav_keyboard(
    active: str = SCHEDULE_NAV_TODAY, scope: str = "group"
) -> InlineKeyboardMarkup:
    """Нижняя навигация просмотра: вкладки, область и вход в настройку.

    Четыре компактные вкладки в два ряда по две, затем явный переключатель
    области `👥 Общее` / `👤 Личное` и «⚙️ Настроить». Активная вкладка
    выделена «• ... •»; активную область называет текст экрана.
    """
    active = normalize_schedule_view(active)
    rows = _schedule_tab_rows(active)
    rows.append(_schedule_scope_row(active, scope))
    rows.append(
        [
            InlineKeyboardButton(
                text=SCHEDULE_SETUP_BUTTON_TEXT,
                callback_data=SCHEDULE_SETUP_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_empty_keyboard(
    active: str,
    scope: str,
    *,
    has_group: bool,
    has_personal: bool,
) -> InlineKeyboardMarkup:
    """Пустая область просмотра: вкладки, область и действия (раздел 6.4).

    Для личной области без единой пары показываем «Скопировать из группы»
    (если общее расписание есть) и «Создать своё» — оба ведут в настройку
    выбранной области. Общее не подменяет пустое личное.
    """
    active = normalize_schedule_view(active)
    rows = _schedule_tab_rows(active)
    rows.append(_schedule_scope_row(active, scope))
    if scope == "personal" and not has_personal:
        personal_row: list[InlineKeyboardButton] = []
        if has_group:
            personal_row.append(
                InlineKeyboardButton(
                    text=BTN_COPY_FROM_GROUP,
                    callback_data="sched_copy",
                )
            )
        personal_row.append(
            InlineKeyboardButton(
                text=BTN_CREATE_OWN,
                callback_data="sched_cfg:personal",
            )
        )
        rows.append(personal_row)
    rows.append(
        [
            InlineKeyboardButton(
                text=SCHEDULE_SETUP_BUTTON_TEXT,
                callback_data=SCHEDULE_SETUP_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_scope_choice_keyboard(
    has_group: bool, has_personal: bool, is_owner: bool = True
) -> InlineKeyboardMarkup:
    """Выбор области настройки: общее расписание группы или своё личное.

    Владельцу доступны обе области, участнику — только личная. Подписи
    подстраиваются под состояние: «Создать», если расписания ещё нет, и
    «Изменить», если оно уже есть.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if is_owner:
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        "👥 Изменить для группы"
                        if has_group
                        else "👥 Создать для группы"
                    ),
                    callback_data="sched_cfg:group",
                )
            ]
        )
        personal_text = (
            "👤 Изменить для себя" if has_personal else "👤 Создать для себя"
        )
    else:
        personal_text = "👤 Создать своё расписание"
    rows.append(
        [
            InlineKeyboardButton(
                text=personal_text,
                callback_data="sched_cfg:personal",
            )
        ]
    )
    if is_owner:
        # Участнику из этого экрана доступен только личный сценарий: «Назад»
        # вернул бы его на тот же пустой экран.
        rows.append(
            [
                InlineKeyboardButton(
                    text="◀️ Назад",
                    callback_data=SCHEDULE_BACK_CALLBACK,
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_manage_keyboard(
    scope: str,
    *,
    has_group: bool,
    has_personal: bool,
    schedule_mode: str,
    is_owner: bool = True,
) -> InlineKeyboardMarkup:
    """Меню настройки выбранной области.

    Первым рядом — явный переключатель области: владельцу доступны обе,
    участнику только личная. Основное действие — правка пар по дням; импорт,
    копирование/сброс личного и режим недели остаются рабочими входами.
    """
    rows: list[list[InlineKeyboardButton]] = []

    if is_owner:
        scope_row: list[InlineKeyboardButton] = []
        for value, label in (
            ("group", BTN_SCOPE_GROUP),
            ("personal", BTN_SCOPE_PERSONAL),
        ):
            text = f"• {label} •" if value == scope else label
            scope_row.append(
                InlineKeyboardButton(
                    text=text, callback_data=f"sched_cfg:{value}"
                )
            )
        rows.append(scope_row)

    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_EDIT_LESSONS,
                callback_data=f"sched_edit:{scope}",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_IMPORT,
                callback_data=f"sched_imp:start:{scope}",
            )
        ]
    )

    if scope == "personal":
        if not has_personal and has_group:
            rows.insert(
                1 if is_owner else 0,
                [
                    InlineKeyboardButton(
                        text=BTN_COPY_FROM_GROUP,
                        callback_data="sched_copy",
                    )
                ],
            )
        if has_personal:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=BTN_RESET,
                        callback_data="sched_clear",
                    )
                ]
            )
    else:
        # Единственный вход в смену режима и чётности — отдельный шаг
        # внутри `schedule.manage`; в личной области его нет.
        rows.append(
            [
                InlineKeyboardButton(
                    text=BTN_MODE_PARITY,
                    callback_data="sched_mode",
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_BACK,
                callback_data=SCHEDULE_BACK_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_mode_keyboard() -> InlineKeyboardMarkup:
    """Выбор режима недели: одна / две недели, отмена возвращает в manage."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_MODE_WEEKLY,
                    callback_data=SCHEDULE_ENABLE_WEEKLY_CALLBACK,
                ),
                InlineKeyboardButton(
                    text=BTN_MODE_BIWEEKLY,
                    callback_data=SCHEDULE_ENABLE_BIWEEKLY_CALLBACK,
                ),
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="sched_mode_cancel",
                )
            ],
        ]
    )


def schedule_clear_confirm_keyboard() -> InlineKeyboardMarkup:
    """Подтверждение сброса личного расписания (раздел 13.2)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_YES_RESET,
                    callback_data="sched_clear_ok",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="sched_clear_cancel",
                )
            ],
        ]
    )


def schedule_delete_confirm_keyboard(
    scope: str, entry_id: int, weekday: int
) -> InlineKeyboardMarkup:
    """✅ Удалить / ❌ Отмена на том же экране дня."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_DELETE_CONFIRM,
                    callback_data=f"sched_del_ok:{scope}:{entry_id}:{weekday}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=f"sched_del_cancel:{scope}:{weekday}",
                )
            ],
        ]
    )


def schedule_day_fill_preview_keyboard(scope: str, weekday: int) -> InlineKeyboardMarkup:
    """✅ Добавить / ❌ Отмена для предпросмотра заполнения дня."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_ADD_CONFIRM,
                    callback_data=f"sched_fill_ok:{scope}:{weekday}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=f"sched_fill_cancel:{scope}:{weekday}",
                )
            ],
        ]
    )


def schedule_edit_weekdays_keyboard(scope: str) -> InlineKeyboardMarkup:
    """Выбор дня для правки пар выбранной области."""
    rows: list[list[InlineKeyboardButton]] = []
    for index, short_name in enumerate(WEEKDAY_SHORT_NAMES):
        if index % 4 == 0:
            rows.append([])
        rows[-1].append(
            InlineKeyboardButton(
                text=short_name,
                callback_data=f"sched_eday:{scope}:{index}",
            )
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="◀️ Назад",
                callback_data=f"sched_cfg:{scope}",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_cancel_keyboard() -> InlineKeyboardMarkup:
    """Единственная кнопка «Отмена» — пока ждём название предмета."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="sched_add:cancel",
                )
            ]
        ]
    )


def _import_scope_row(scope: str, is_owner: bool) -> list[InlineKeyboardButton]:
    """Переключатель области импорта: участнику доступна только личная."""
    values = (
        (("group", BTN_SCOPE_GROUP), ("personal", BTN_SCOPE_PERSONAL))
        if is_owner
        else (("personal", BTN_SCOPE_PERSONAL),)
    )
    row: list[InlineKeyboardButton] = []
    for value, label in values:
        text = f"• {label} •" if value == scope else label
        row.append(
            InlineKeyboardButton(
                text=text, callback_data=f"sched_imp:scope:{value}"
            )
        )
    return row


def schedule_import_input_keyboard(
    scope: str, *, is_owner: bool
) -> InlineKeyboardMarkup:
    """Экран ввода импорта: область и отмена.

    Текст в TG распознаётся сразу, поэтому отдельной кнопки «Распознать»
    здесь нет — это platform-only отличие VK (раздел 12.1).
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            _import_scope_row(scope, is_owner),
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL, callback_data="sched_imp:cancel"
                )
            ],
        ]
    )


def schedule_import_confirm_keyboard(has_existing: bool) -> InlineKeyboardMarkup:
    """Предпросмотр импорта: дополнить/заменить или отбросить.

    В непустой области замена стирает её целиком — поэтому это отдельная
    кнопка с подтверждением. В пустой области добавлять нечего: там
    сохранение одно, и вопрос «дополнить/заменить» пользователю не задаём.
    «Назад» и «Отмена» не теряют распознанное молча: оба спрашивают, отбросить
    ли черновик.
    """
    if has_existing:
        save_row = [
            InlineKeyboardButton(text=BTN_APPEND, callback_data="sched_imp:save:append"),
            InlineKeyboardButton(
                text=BTN_REPLACE_ALL, callback_data="sched_imp:replace"
            ),
        ]
    else:
        save_row = [
            InlineKeyboardButton(
                text=BTN_IMPORT_SAVE, callback_data="sched_imp:save:append"
            )
        ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            save_row,
            [InlineKeyboardButton(text=BTN_BACK, callback_data="sched_imp:discard")],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL, callback_data="sched_imp:discard"
                )
            ],
        ]
    )


def schedule_import_replace_confirm_keyboard() -> InlineKeyboardMarkup:
    """Подтверждение замены расписания целиком (раздел 13.2)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_YES_REPLACE, callback_data="sched_imp:replace:ok"
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL, callback_data="sched_imp:replace:cancel"
                )
            ],
        ]
    )


def schedule_import_discard_confirm_keyboard() -> InlineKeyboardMarkup:
    """Подтверждение отбрасывания распознанного черновика."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_DISCARD_CONFIRM, callback_data="sched_imp:discard:ok"
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL, callback_data="sched_imp:discard:cancel"
                )
            ],
        ]
    )


def schedule_open_keyboard() -> InlineKeyboardMarkup:
    """Кнопка «Открыть расписание» после успешного импорта."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=SCHEDULE_OPEN_BUTTON_TEXT,
                    callback_data=SCHEDULE_OPEN_CALLBACK,
                )
            ]
        ]
    )


def schedule_parity_keyboard() -> InlineKeyboardMarkup:
    """Выбор чётности идущей недели при включении режима «две недели».

    Бэкенду нужна точка отсчёта: без неё он не знает, какая неделя сейчас
    нечётная, и отвечает 400.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"1️⃣ {BTN_PARITY_ODD}",
                    callback_data="sched_parity:odd",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"2️⃣ {BTN_PARITY_EVEN}",
                    callback_data="sched_parity:even",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="sched_parity_cancel",
                )
            ],
        ]
    )


def schedule_week_type_keyboard(
    scope: str, weekday: int
) -> InlineKeyboardMarkup:
    """Выбор типа недели для нового слота в режиме «две недели».

    Значения совпадают с `week_type` бэкенда; `every` — пара каждую неделю.
    Область и день едут в `callback_data`, чтобы следующий шаг не зависел от
    того, что успело сохраниться в FSM.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=SCHEDULE_WEEK_EVERY_HEADER,
                    callback_data=f"sched_wtype:{scope}:{weekday}:{WEEK_TYPE_EVERY}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=SCHEDULE_WEEK_EVEN_HEADER,
                    callback_data=f"sched_wtype:{scope}:{weekday}:{WEEK_TYPE_EVEN}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=SCHEDULE_WEEK_ODD_HEADER,
                    callback_data=f"sched_wtype:{scope}:{weekday}:{WEEK_TYPE_ODD}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data="sched_add:cancel",
                )
            ],
        ]
    )


def search_cancel_keyboard() -> InlineKeyboardMarkup:
    """Единственная кнопка «Отмена» — пока ждём поисковый запрос."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="search:cancel",
                )
            ]
        ]
    )


def notification_digest_keyboard() -> InlineKeyboardMarkup:
    """Под сводкой — только вход в задания; настройки живут в карточке группы."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_OPEN_HOMEWORK,
                    callback_data=NOTIF_OPEN_LIST_CALLBACK,
                )
            ]
        ]
    )


def _lead_days_label(days: int) -> str:
    """«за 1 день», «за 3 дня», «за 7 дней»."""
    if days == 0:
        return "в день сдачи"
    if days % 10 == 1 and days % 100 != 11:
        word = "день"
    elif 2 <= days % 10 <= 4 and not 12 <= days % 100 <= 14:
        word = "дня"
    else:
        word = "дней"
    return f"за {days} {word}"


def notification_settings_keyboard(settings: dict) -> InlineKeyboardMarkup:
    """Инлайн-клавиатура экрана настроек уведомлений.

    Переключатели сразу шлют PATCH и перерисовывают экран, поэтому подписи
    отражают ТЕКУЩЕЕ состояние. Время и число дней открывают отдельные экраны
    с ручным вводом.
    """
    enabled = bool(settings.get("enabled"))
    overdue = bool(settings.get("include_overdue"))
    lead_days = settings.get("lead_days")
    if not isinstance(lead_days, int):
        lead_days = 1
    notify_time = settings.get("notify_time") or "19:00"
    offset = settings.get("timezone_offset_minutes")
    if not isinstance(offset, int):
        offset = 0

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=(
                    "🔔 Уведомления: Вкл" if enabled else "🔕 Уведомления: Выкл"
                ),
                callback_data=NOTIF_TOGGLE_ENABLED_CALLBACK,
            ),
            InlineKeyboardButton(
                text=(
                    "🔴 Просроченные: Вкл"
                    if overdue
                    else "⚪ Просроченные: Выкл"
                ),
                callback_data=NOTIF_TOGGLE_OVERDUE_CALLBACK,
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"⏰ Время: {notify_time}",
                callback_data=NOTIF_TIME_CALLBACK,
            ),
            InlineKeyboardButton(
                text=f"📆 Начинать {_lead_days_label(lead_days)}",
                callback_data=NOTIF_LEAD_DAYS_CALLBACK,
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🌍 Пояс: {format_timezone_label(offset)}",
                callback_data=NOTIF_TZ_CALLBACK,
            )
        ],
        [
            InlineKeyboardButton(
                text=NOTIF_BACK_BUTTON_TEXT,
                callback_data="grp:back",
            )
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def notification_time_keyboard() -> InlineKeyboardMarkup:
    """Подменю времени: пресеты в два ряда + ручной ввод и отмена."""
    rows: list[list[InlineKeyboardButton]] = []
    for index in range(0, len(NOTIFICATION_TIME_PRESETS), 4):
        chunk = NOTIFICATION_TIME_PRESETS[index : index + 4]
        rows.append(
            [
                InlineKeyboardButton(text=preset, callback_data=f"notif:set_time:{preset}")
                for preset in chunk
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=NOTIF_TIME_CUSTOM_BUTTON_TEXT,
                callback_data=NOTIF_TIME_CUSTOM_CALLBACK,
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=NOTIF_BACK_BUTTON_TEXT,
                callback_data=NOTIF_OPEN_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def notification_time_cancel_keyboard() -> InlineKeyboardMarkup:
    """Кнопка «Отмена» на шаге ручного ввода времени или числа дней."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=NOTIF_CANCEL_BUTTON_TEXT,
                    callback_data=NOTIF_OPEN_CALLBACK,
                )
            ]
        ]
    )


def notification_timezone_keyboard() -> InlineKeyboardMarkup:
    """Подменю часового пояса: основные пояса UTC+0…UTC+12 и «Назад»."""
    rows: list[list[InlineKeyboardButton]] = []
    for index in range(0, len(NOTIFICATION_TIMEZONE_OFFSETS), 2):
        chunk = NOTIFICATION_TIMEZONE_OFFSETS[index : index + 2]
        rows.append(
            [
                InlineKeyboardButton(
                    text=format_timezone_label(minutes),
                    callback_data=f"{NOTIF_SET_TZ_CALLBACK_PREFIX}{minutes}",
                )
                for minutes in chunk
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=NOTIF_BACK_BUTTON_TEXT,
                callback_data=NOTIF_OPEN_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
