"""JSON-клавиатуры VK-бота.

ВК не понимает aiogram-разметку: клавиатура — обычный JSON с массивом рядов
кнопок. Нижняя клавиатура заменяет слэш-команды, inline-клавиатура несёт
`callback`-кнопки с payload.
"""

from __future__ import annotations

import json

# Тексты нижней клавиатуры — контракт с диспетчером сообщений.
BTN_HOMEWORK = "📋 Задания"
BTN_SCHEDULE = "📅 Расписание"
BTN_SEARCH = "🔍 Поиск"
BTN_GROUP = "👥 Группа"
BTN_NOTIFICATIONS = "🔔 Уведомления"
BTN_APP = "📱 Приложение"

MAIN_MENU_BUTTONS = frozenset(
    {
        BTN_HOMEWORK,
        BTN_SCHEDULE,
        BTN_SEARCH,
        BTN_GROUP,
    }
)

# Политика публикации: значения совпадают с бэкендом.
POLICY_EVERYONE = "everyone"
POLICY_OWNER_ONLY = "owner_only"

# Ограничения VK на inline-клавиатуру: не более 10 кнопок и 6 рядов.
# В настройках группы кнопки прав занимаем по две в ряд, иначе владелец
# большой группы упирается в лимит и messages.send/edit отвечает 911.
MAX_INLINE_BUTTONS = 10
MAX_INLINE_ROWS = 6
MAX_MEMBER_BUTTONS = 8
PERMISSION_BUTTONS_PER_ROW = 2


def _payload(command: str, **extra) -> str:
    """Payload callback-кнопки: команда + параметры, компактный JSON."""
    data = {"command": command, **extra}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def text_button(label: str) -> dict:
    return {"action": {"type": "text", "label": label}}


def callback_button(label: str, command: str, **extra) -> dict:
    return {
        "action": {
            "type": "callback",
            "label": label,
            "payload": _payload(command, **extra),
        }
    }


def open_app_button(app_id: int, label: str = BTN_APP) -> dict:
    """Кнопка запуска VK Mini App (нужен ID приложения)."""
    return {"action": {"type": "open_app", "label": label, "app_id": app_id}}


def keyboard(rows: list[list[dict]], *, inline: bool = False) -> dict:
    return {"one_time": False, "inline": inline, "buttons": rows}


def main_keyboard(vk_app_id: int | None = None) -> dict:
    """Нижнее меню: те же четыре раздела, что в Telegram-боте."""
    rows = [
        [text_button(BTN_HOMEWORK), text_button(BTN_SCHEDULE)],
        [text_button(BTN_SEARCH), text_button(BTN_GROUP)],
    ]
    if vk_app_id:
        rows.append([open_app_button(vk_app_id)])
    return keyboard(rows)


def empty_keyboard() -> dict:
    """Пустая клавиатура: явно убирает нижнее меню ВК."""
    return keyboard([], inline=False)


def onboarding_keyboard() -> dict:
    return keyboard(
        [
            [callback_button("Создать группу", "onboarding:create")],
            [callback_button("Войти по коду", "onboarding:join")],
        ],
        inline=True,
    )


def cancel_keyboard() -> dict:
    return keyboard(
        [[callback_button("❌ Отмена", "cancel")]],
        inline=True,
    )


def group_screen_keyboard(is_owner: bool) -> dict:
    """Кнопки экрана группы как в TG: QR, уведомления, настройки, выход."""
    rows = [
        [callback_button("📱 QR-код приглашения", "group:qr")],
        [callback_button(BTN_NOTIFICATIONS, "section:notifications")],
    ]
    if is_owner:
        rows.append([callback_button("⚙️ Настройки группы", "group:settings")])
    rows.append([callback_button("🚪 Выйти из группы", "group:leave")])
    return keyboard(rows, inline=True)


def members_keyboard(members: list[dict], posting_policy: str) -> dict:
    """Экран `/members`: права участников и политика, как в TG.

    VK ограничивает inline-клавиатуру 10 кнопками и 6 рядами, поэтому права
    показываем по две в ряд для первых `MAX_MEMBER_BUTTONS` участников.
    """
    buttons: list[dict] = []
    for member in members:
        if member.get("is_owner"):
            continue
        target = _member_platform(member)
        if target is None:
            continue
        platform, user_id = target
        can_post = bool(member.get("can_post"))
        marker = "✅" if can_post else "🚫"
        buttons.append(
            callback_button(
                f"{marker} {_member_label(member)}",
                "members:perm",
                platform=platform,
                user_id=user_id,
                can_post=not can_post,
            )
        )

    buttons = buttons[:MAX_MEMBER_BUTTONS]
    rows = [
        buttons[index : index + PERMISSION_BUTTONS_PER_ROW]
        for index in range(0, len(buttons), PERMISSION_BUTTONS_PER_ROW)
    ]

    if posting_policy == POLICY_EVERYONE:
        policy_label = "Новым участникам: запретить"
        policy_value = POLICY_OWNER_ONLY
    else:
        policy_label = "Новым участникам: разрешить добавлять"
        policy_value = POLICY_EVERYONE
    rows.append(
        [callback_button(policy_label, "members:policy", policy=policy_value)]
    )
    return keyboard(rows, inline=True)


def leave_confirmation_keyboard() -> dict:
    return keyboard(
        [
            [
                callback_button("Да, выйти", "leave:confirm"),
                callback_button("Отмена", "leave:cancel"),
            ]
        ],
        inline=True,
    )


def _member_platform(member: dict) -> tuple[str, int] | None:
    """Платформа и id участника: VK приоритетнее, иначе Telegram."""
    if member.get("vk_user_id") is not None:
        return "vk", int(member["vk_user_id"])
    if member.get("telegram_user_id") is not None:
        return "tg", int(member["telegram_user_id"])
    return None


def settings_keyboard(members: list[dict], posting_policy: str) -> dict:
    """Экран настроек: права участников и политика для новых.

    В payload кнопки едет платформа цели: владелец VK-группы может управлять
    и Telegram-, и VK-участниками, поэтому одного id недостаточно.

    VK разрешает не больше 10 кнопок и 6 рядов во inline-клавиатуре, поэтому
    права показываем для первых `MAX_MEMBER_BUTTONS` участников по две
    кнопки в ряд: 4 ряда прав + политика + «назад» = ровно 6 рядов.
    """
    buttons: list[dict] = []
    for member in members:
        if member.get("is_owner"):
            continue
        target = _member_platform(member)
        if target is None:
            continue
        platform, user_id = target
        can_post = bool(member.get("can_post"))
        marker = "✅" if can_post else "🚫"
        name = _member_label(member)
        buttons.append(
            callback_button(
                f"{marker} {name}",
                "settings:perm",
                platform=platform,
                user_id=user_id,
                can_post=not can_post,
            )
        )

    buttons = buttons[:MAX_MEMBER_BUTTONS]
    rows = [
        buttons[index : index + PERMISSION_BUTTONS_PER_ROW]
        for index in range(0, len(buttons), PERMISSION_BUTTONS_PER_ROW)
    ]

    if posting_policy == POLICY_EVERYONE:
        policy_label = "Новым участникам: запретить"
        policy_value = POLICY_OWNER_ONLY
    else:
        policy_label = "Новым участникам: разрешить добавлять"
        policy_value = POLICY_EVERYONE
    rows.append(
        [callback_button(policy_label, "settings:policy", policy=policy_value)]
    )
    rows.append([callback_button("◀️ К группе", "group:back")])
    return keyboard(rows, inline=True)


def _member_label(member: dict) -> str:
    """Короткое имя для подписи кнопки (без HTML и лишней длины)."""
    name = (
        (member.get("first_name") or "").strip()
        or (member.get("username") or "").strip().lstrip("@")
        or (member.get("full_name") or "").strip()
    )
    if not name:
        if member.get("vk_user_id") is not None:
            name = f"VK #{member['vk_user_id']}"
        elif member.get("telegram_user_id") is not None:
            name = f"TG #{member['telegram_user_id']}"
        else:  # pragma: no cover — участник без id невозможен
            name = "Участник"
    return name[:28]


def vk_invite_link(vk_app_id: int | None, invite_code: str) -> str:
    """Ссылка приглашения VK Mini App: `#join_<CODE>`."""
    code = (invite_code or "").strip()
    if not vk_app_id or not code:
        return ""
    return f"https://vk.com/app{vk_app_id}#join_{code}"


# --- Шаг 27.4: задания, расписание и уведомления ---
#
# VK разрешает не больше 10 кнопок и 6 рядов. Поэтому длинные списки режем
# на страницы по два задания: в каждой строке — inline-отметка, файлы и вход
# в карточку. Карточка добавляет правку/удаление и остаётся VK-only экраном,
# потому что в TG этих действий в отдельной карточке нет.

HOMEWORK_PAGE_SIZE = 2
SCHEDULE_PAGE_SIZE = 8
SUBJECT_PAGE_SIZE = 6
TIMEZONE_PAGE_SIZE = 7

HOMEWORK_SCOPE_GROUP = "group"
HOMEWORK_SCOPE_PERSONAL = "personal"

SCHEDULE_SCOPE_EFFECTIVE = "effective"
SCHEDULE_SCOPE_GROUP = "group"
SCHEDULE_SCOPE_PERSONAL = "personal"
SCHEDULE_SCOPE_LABELS = {
    SCHEDULE_SCOPE_EFFECTIVE: "🔄 Действующее",
    SCHEDULE_SCOPE_GROUP: "👥 Общее",
    SCHEDULE_SCOPE_PERSONAL: "👤 Личное",
}
SCHEDULE_SCOPE_NEXT = {
    SCHEDULE_SCOPE_EFFECTIVE: SCHEDULE_SCOPE_GROUP,
    SCHEDULE_SCOPE_GROUP: SCHEDULE_SCOPE_PERSONAL,
    SCHEDULE_SCOPE_PERSONAL: SCHEDULE_SCOPE_EFFECTIVE,
}

NOTIF_DAYS_BEFORE = (0, 1, 2, 3, 7)
NOTIF_DAY_LABELS = {
    0: "В день сдачи",
    1: "За 1 день",
    2: "За 2 дня",
    3: "За 3 дня",
    7: "За неделю",
}
NOTIF_TIME_PRESETS = (
    "08:00",
    "09:00",
    "12:00",
    "18:00",
    "19:00",
    "20:00",
    "21:00",
    "22:00",
)
# Основные пояса: каждый час от UTC+0 до UTC+12 (как в Telegram-боте).
NOTIFICATION_TIMEZONE_OFFSETS = tuple(range(0, 13 * 60, 60))


def _short(text: object, limit: int) -> str:
    """Короткая подпись кнопки без переносов строк."""
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _is_completed(item: dict, user_id: int) -> bool:
    """Отметка выполнения: новый флаг бэкенда или legacy completed_by."""
    completed = item.get("completed")
    if isinstance(completed, bool):
        return completed
    return user_id in (item.get("completed_by") or [])


def _page_count(total: int, per_page: int) -> int:
    return max(1, (total + per_page - 1) // per_page)


def _page_slice(items: list, page: int, per_page: int) -> tuple[list, int, int]:
    pages = _page_count(len(items), per_page)
    page = max(0, min(page, pages - 1))
    start = page * per_page
    return items[start : start + per_page], page, pages


def _nav_row(command: str, page: int, pages: int, **extra) -> list[dict]:
    """Ряд «◀ / ▶» для длинного списка (стрелки влезают в лимит)."""
    return [
        callback_button("◀", command, page=max(0, page - 1), **extra),
        callback_button("▶", command, page=min(pages - 1, page + 1), **extra),
    ]


def empty_inline_keyboard() -> dict:
    """Пустая inline-клавиатура: убрать кнопки под сообщением."""
    return keyboard([], inline=True)


def homework_list_keyboard(
    items: list[dict],
    *,
    user_id: int,
    page: int = 0,
    include_archived: bool = False,
    sort_by: str = "deadline",
    show_controls: bool = True,
    show_add: bool = True,
) -> dict:
    """Список заданий: 2 строки-задания + фильтры + навигация.

    В строке задания — те же действия, что в первой строке TG-списка:
    inline-отметка выполнения, вложения и вход в карточку (в карточке —
    правка и удаление). Сортировка и архив переключаются отдельными
    кнопками, как в TG; пагинация — вынужденное различие VK.
    """
    if sort_by not in ("subject", "deadline"):
        sort_by = "deadline"
    visible, page, pages = _page_slice(items, page, HOMEWORK_PAGE_SIZE)
    archive_flag = 1 if include_archived else 0
    rows: list[list[dict]] = []

    start = page * HOMEWORK_PAGE_SIZE
    for offset, item in enumerate(visible, start=1):
        completed = _is_completed(item, user_id)
        marker = "↩️" if completed else "✅"
        label = _short(item.get("description") or "Без описания", 30)
        row = [
            callback_button(
                f"{marker} {start + offset}. {label}",
                "hw:toggle",
                id=int(item["id"]),
                archive=archive_flag,
                sort=sort_by,
                page=page,
                view="list",
            )
        ]
        attachments = item.get("attachments") or []
        if attachments:
            row.append(
                callback_button(
                    f"📎 Файлы ({len(attachments)})",
                    "hw:files",
                    id=int(item["id"]),
                    archive=archive_flag,
                    sort=sort_by,
                    page=page,
                    view="list",
                )
            )
        row.append(
            callback_button(
                "📋 Открыть",
                "hw:card",
                id=int(item["id"]),
                archive=archive_flag,
                sort=sort_by,
                page=page,
            )
        )
        rows.append(row)

    if show_controls:
        target = "subject" if sort_by == "deadline" else "deadline"
        sort_label = (
            "📚 По предметам" if sort_by == "deadline" else "🔥 По срочности"
        )
        controls = [
            callback_button(
                sort_label, "hw:sort", sort=target, archive=archive_flag, page=0
            ),
            callback_button(
                "📋 Актуальные" if include_archived else "🗄 Архив",
                "hw:archive",
                archive=0 if include_archived else 1,
                sort=sort_by,
                page=0,
            ),
        ]
        # «Добавить» остаётся в списке, пока хватает лимита кнопок: на
        # многостраничном списке его место занимает навигация.
        if show_add and pages == 1:
            controls.append(callback_button("➕ Добавить", "add:start"))
        rows.append(controls)

    if pages > 1:
        rows.append(
            [
                callback_button(
                    "◀",
                    "hw:list",
                    archive=archive_flag,
                    sort=sort_by,
                    page=max(0, page - 1),
                ),
                callback_button(
                    "▶",
                    "hw:list",
                    archive=archive_flag,
                    sort=sort_by,
                    page=min(pages - 1, page + 1),
                ),
            ]
        )
    return keyboard(rows, inline=True)


def homework_card_keyboard(
    item: dict,
    *,
    user_id: int,
    archive: int = 0,
    sort_by: str = "deadline",
    page: int = 0,
) -> dict:
    """Карточка задания: отметка, файлы, правка/удаление, назад."""
    completed = _is_completed(item, user_id)
    item_id = int(item["id"])
    rows: list[list[dict]] = [
        [
            callback_button(
                "↩️ Снять отметку" if completed else "✅ Отметить выполненным",
                "hw:toggle",
                id=item_id,
                archive=archive,
                sort=sort_by,
                page=page,
                view="card",
            )
        ]
    ]
    attachments = item.get("attachments") or []
    if attachments:
        rows.append(
            [
                callback_button(
                    f"📎 Файлы ({len(attachments)})",
                    "hw:files",
                    id=item_id,
                )
            ]
        )
    if item.get("can_edit"):
        rows.append(
            [
                callback_button("✏️ Изменить", "hw:edit", id=item_id),
                callback_button("🗑 Удалить", "hw:delete", id=item_id),
            ]
        )
    rows.append(
        [
            callback_button(
                "◀ К списку",
                "hw:list",
                archive=archive,
                sort=sort_by,
                page=page,
            )
        ]
    )
    return keyboard(rows, inline=True)


def homework_edit_keyboard(item: dict) -> dict:
    """Меню правки задания: предмет, описание, срок, вложения, назад.

    Набор повторяет TG: удаление живёт в карточке/списке, а не в меню правки.
    """
    item_id = int(item["id"])
    attachments_count = len(item.get("attachments") or [])
    return keyboard(
        [
            [
                callback_button("📚 Предмет", "hw:edit_subject", id=item_id),
                callback_button("📝 Описание", "hw:edit_description", id=item_id),
            ],
            [
                callback_button("📅 Срок", "hw:edit_deadline", id=item_id),
            ],
            [
                callback_button(
                    f"📎 Вложения ({attachments_count}/5)",
                    "hw:edit_attachments",
                    id=item_id,
                )
            ],
            [
                callback_button("◀️ Назад", "hw:edit_back", id=item_id),
            ],
        ],
        inline=True,
    )


def homework_deadline_keyboard(item: dict, *, has_schedule_date: bool = False) -> dict:
    """Способы задать срок задания."""
    item_id = int(item["id"])
    rows: list[list[dict]] = []
    if has_schedule_date:
        rows.append(
            [
                callback_button(
                    "📆 По расписанию",
                    "hw:edit_deadline_sched",
                    id=item_id,
                )
            ]
        )
    rows.append(
        [
            callback_button(
                "✏️ Ввести дату", "hw:edit_deadline_input", id=item_id
            )
        ]
    )
    rows.append(
        [callback_button("🚫 Без срока", "hw:edit_deadline_none", id=item_id)]
    )
    rows.append(
        [callback_button("◀ Назад", "hw:edit_back", id=item_id)]
    )
    return keyboard(rows, inline=True)


def homework_attachments_keyboard(item: dict) -> dict:
    """Экран вложений: по две кнопки удаления в ряд + добавить/назад."""
    item_id = int(item["id"])
    attachments = list(item.get("attachments") or [])
    buttons = [
        callback_button(
            f"❌ {_short(attachment.get('mime_type') or 'файл', 18)}",
            "hw:att_delete",
            id=item_id,
            att=int(attachment["id"]),
        )
        for attachment in attachments
    ]
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    rows.append(
        [callback_button("➕ Добавить файл", "hw:att_add", id=item_id)]
    )
    rows.append(
        [callback_button("◀ Назад", "hw:edit_back", id=item_id)]
    )
    return keyboard(rows, inline=True)


def homework_delete_keyboard(item_id: int) -> dict:
    """Подтверждение удаления: необратимо, поэтому явный выбор."""
    return keyboard(
        [
            [
                callback_button(
                    "🗑 Да, удалить", "hw:delete_yes", id=int(item_id)
                ),
                callback_button("❌ Отмена", "hw:delete_no", id=int(item_id)),
            ]
        ],
        inline=True,
    )


def homework_draft_keyboard(
    is_duplicate: bool = False,
    *,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> dict:
    """Подтверждение черновика свободного текста (Шаг 28.2).

    Набор повторяет TG: для дубликата — «не создавать» и «всё равно», для
    обычного черновика — «всё верно» и «отменить». Переключатель области
    виден только участнику с правом публикации.
    """
    rows: list[list[dict]] = []
    if can_toggle_scope:
        label = (
            "👥 Сделать групповым"
            if scope == HOMEWORK_SCOPE_PERSONAL
            else "👤 Сделать личным"
        )
        rows.append([callback_button(label, "hw:draft_scope")])

    if is_duplicate:
        rows.append(
            [
                callback_button(
                    "🔁 Это то же самое (не создавать)",
                    "hw:draft_dup_skip",
                )
            ]
        )
        rows.append([callback_button("➕ Добавить всё равно", "hw:draft_confirm")])
        rows.append(
            [
                callback_button("🔄 Уточнить", "hw:draft_clarify"),
                callback_button("❌ Отмена", "hw:draft_cancel"),
            ]
        )
    else:
        rows.append(
            [
                callback_button("✅ Всё верно", "hw:draft_confirm"),
                callback_button("❌ Отменить", "hw:draft_cancel"),
            ]
        )
        rows.append([callback_button("🔄 Уточнить", "hw:draft_clarify")])
    return keyboard(rows, inline=True)


def add_scope_keyboard(can_post: bool) -> dict:
    """Кому добавить задание: группе (если есть право) или только себе."""
    rows: list[list[dict]] = []
    if can_post:
        rows.append(
            [callback_button("👥 Для группы", "add:scope", scope="group")]
        )
    rows.append(
        [callback_button("👤 Только для себя", "add:scope", scope="personal")]
    )
    rows.append([callback_button("❌ Отмена", "add:cancel")])
    return keyboard(rows, inline=True)


def add_subject_keyboard(subjects: list[str], page: int = 0) -> dict:
    """Предмет из расписания (по 2 в ряд) + ручной ввод + отмена.

    В payload едет индекс, а не название: лимит payload VK — 255 байт, а
    предмет может быть длинным.
    """
    visible, page, pages = _page_slice(
        list(range(len(subjects))), page, SUBJECT_PAGE_SIZE
    )
    rows: list[list[dict]] = []
    for offset in range(0, len(visible), 2):
        chunk = visible[offset : offset + 2]
        rows.append(
            [
                callback_button(
                    _short(subjects[index], 28),
                    "add:subject",
                    index=index,
                )
                for index in chunk
            ]
        )
    if pages > 1:
        rows.append(_nav_row("add:subject_page", page, pages))
    rows.append(
        [callback_button("✏️ Ввести вручную", "add:subject_manual")]
    )
    rows.append([callback_button("❌ Отмена", "add:cancel")])
    return keyboard(rows, inline=True)


def add_deadline_keyboard(
    *, schedule_date: str | None = None
) -> dict:
    """Срок нового задания: ближайшая пара, ручная дата или без срока."""
    rows: list[list[dict]] = []
    if schedule_date:
        rows.append(
            [
                callback_button(
                    f"📅 Ближайшая пара ({schedule_date})",
                    "add:deadline_sched",
                )
            ]
        )
    rows.append(
        [callback_button("✏️ Ввести дату", "add:deadline_input")]
    )
    rows.append([callback_button("🚫 Без срока", "add:deadline_none")])
    rows.append([callback_button("❌ Отмена", "add:cancel")])
    return keyboard(rows, inline=True)


def add_save_keyboard() -> dict:
    """Шаг вложений: сохранить задание или отменить."""
    return keyboard(
        [
            [callback_button("✅ Сохранить", "add:save")],
            [callback_button("❌ Отмена", "add:cancel")],
        ],
        inline=True,
    )


SCHEDULE_NAV_TODAY = "today"
SCHEDULE_NAV_TOMORROW = "tomorrow"
SCHEDULE_NAV_THIS_WEEK = "this_week"
SCHEDULE_NAV_NEXT_WEEK = "next_week"
SCHEDULE_NAV_LABELS = {
    SCHEDULE_NAV_TODAY: "Сегодня",
    SCHEDULE_NAV_TOMORROW: "Завтра",
    SCHEDULE_NAV_THIS_WEEK: "Эта неделя",
    SCHEDULE_NAV_NEXT_WEEK: "Следующая неделя",
}
SCHEDULE_NAV_ROWS = (
    (SCHEDULE_NAV_TODAY, SCHEDULE_NAV_TOMORROW),
    (SCHEDULE_NAV_THIS_WEEK, SCHEDULE_NAV_NEXT_WEEK),
)


def schedule_view_keyboard(*, active: str = SCHEDULE_NAV_TODAY) -> dict:
    """Просмотр расписания: четыре вкладки периода и вход в настройку.

    Как в Telegram: две вкладки в ряду, активная выделена «• ... •».
    Фильтра области здесь нет — просмотр всегда действующий (`effective`).
    """
    if active not in SCHEDULE_NAV_LABELS:
        active = SCHEDULE_NAV_TODAY
    rows: list[list[dict]] = [
        [
            callback_button(
                (
                    f"• {SCHEDULE_NAV_LABELS[tab]} •"
                    if tab == active
                    else SCHEDULE_NAV_LABELS[tab]
                ),
                "sched:view",
                view=tab,
            )
            for tab in tab_row
        ]
        for tab_row in SCHEDULE_NAV_ROWS
    ]
    rows.append([callback_button("⚙️ Настроить", "sched:cfg")])
    return keyboard(rows, inline=True)


def schedule_settings_keyboard(
    *, has_group: bool, has_personal: bool, is_owner: bool
) -> dict:
    """Выбор области настройки: общее расписание группы или своё личное."""
    rows: list[list[dict]] = []
    if is_owner:
        rows.append(
            [
                callback_button(
                    (
                        "👥 Изменить для группы"
                        if has_group
                        else "👥 Создать для группы"
                    ),
                    "sched:cfg_scope",
                    scope="group",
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
            callback_button(
                personal_text, "sched:cfg_scope", scope="personal"
            )
        ]
    )
    if is_owner:
        rows.append(
            [callback_button("◀️ Назад", "sched:view", view=SCHEDULE_NAV_TODAY)]
        )
    return keyboard(rows, inline=True)


def schedule_manage_keyboard(
    scope: str,
    *,
    has_group: bool,
    has_personal: bool,
    schedule_mode: str,
) -> dict:
    """Меню настройки области: пары, импорт, режим недели, копия/сброс."""
    rows: list[list[dict]] = []
    if scope == SCHEDULE_SCOPE_PERSONAL:
        if not has_personal and has_group:
            rows.append(
                [callback_button("📋 Скопировать из группы", "sched:copy")]
            )
        rows.append(
            [
                callback_button(
                    "✏️ Добавить / править пары",
                    "sched:edit",
                    scope="personal",
                )
            ]
        )
        rows.append(
            [
                callback_button(
                    "📷 Загрузить фото / файл / текст",
                    "sched:imp_start",
                    scope="personal",
                )
            ]
        )
        if has_personal:
            rows.append(
                [
                    callback_button(
                        (
                            "↩️ Вернуться к расписанию группы"
                            if has_group
                            else "🗑 Удалить своё расписание"
                        ),
                        "sched:clear",
                    )
                ]
            )
    else:
        rows.append(
            [
                callback_button(
                    "✏️ Добавить / править пары", "sched:edit", scope="group"
                )
            ]
        )
        rows.append(
            [
                callback_button(
                    "📷 Загрузить фото / файл / текст",
                    "sched:imp_start",
                    scope="group",
                )
            ]
        )
        if schedule_mode == "biweekly":
            rows.append(
                [
                    callback_button(
                        "🔄 Сменить чётность недели", "sched:mode", mode="biweekly"
                    )
                ]
            )
            rows.append(
                [
                    callback_button(
                        "🔁 Режим: 1 неделя", "sched:mode_weekly"
                    )
                ]
            )
        else:
            rows.append(
                [
                    callback_button(
                        "🔁 Режим: 2 недели (чёт/нечёт)",
                        "sched:mode",
                        mode="biweekly",
                    )
                ]
            )
    rows.append(
        [callback_button("◀️ Назад", "sched:view", view=SCHEDULE_NAV_TODAY)]
    )
    return keyboard(rows, inline=True)


def schedule_weekdays_keyboard(scope: str) -> dict:
    """Выбор дня недели для правки пар выбранной области."""
    rows: list[list[dict]] = []
    for index, short_name in enumerate(("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")):
        if index % 4 == 0:
            rows.append([])
        rows[-1].append(
            callback_button(
                short_name, "sched:eday", scope=scope, weekday=index
            )
        )
    rows.append(
        [callback_button("◀️ Назад", "sched:cfg_scope", scope=scope)]
    )
    return keyboard(rows, inline=True)


def schedule_day_edit_keyboard(
    entries: list[dict], *, scope: str, weekday: int
) -> dict:
    """Экран правки дня: удаление пар этого дня, добавление и возврат.

    VK разрешает 10 кнопок, поэтому в ряды удаления попадает не больше восьми
    пар; добавление и возврат всегда остаются.
    """
    rows: list[list[dict]] = []
    delete_buttons = []
    for entry in entries[:8]:
        subject = _short(entry.get("subject") or "", 20)
        suffix = {"odd": " (нечёт)", "even": " (чёт)"}.get(
            str(entry.get("week_type") or ""), ""
        )
        delete_buttons.append(
            callback_button(
                f"🗑 {subject}{suffix}",
                "sched:del",
                scope=scope,
                weekday=weekday,
                id=entry.get("id"),
            )
        )
    # По две кнопки в ряд: 8 пар + «Добавить» + «Назад» = 6 рядов и 10 кнопок.
    for index in range(0, len(delete_buttons), 2):
        rows.append(delete_buttons[index : index + 2])
    rows.append(
        [
            callback_button(
                "➕ Добавить пары", "sched:add", scope=scope, weekday=weekday
            )
        ]
    )
    rows.append(
        [callback_button("◀️ К выбору дня", "sched:edit", scope=scope)]
    )
    return keyboard(rows, inline=True)


def schedule_add_cancel_keyboard() -> dict:
    """Отмена ввода пар дня."""
    return keyboard(
        [[callback_button("❌ Отмена", "sched:add_cancel")]], inline=True
    )


def schedule_parity_keyboard() -> dict:
    """Чётность идущей недели при включении режима «две недели»."""
    return keyboard(
        [
            [callback_button("1️⃣ Нечётная", "sched:parity", parity="odd")],
            [callback_button("2️⃣ Чётная", "sched:parity", parity="even")],
            [callback_button("❌ Отмена", "sched:add_cancel")],
        ],
        inline=True,
    )


def schedule_open_keyboard() -> dict:
    """«Открыть расписание» после успешного импорта."""
    return keyboard(
        [
            [
                callback_button(
                    "📅 Открыть расписание",
                    "sched:view",
                    view=SCHEDULE_NAV_TODAY,
                )
            ]
        ],
        inline=True,
    )


def schedule_import_scope_keyboard(can_edit_group: bool) -> dict:
    """Область импорта: общее расписание (владельцу) или личное."""
    rows: list[list[dict]] = []
    if can_edit_group:
        rows.append(
            [callback_button("👥 Общее", "sched:import_scope", scope="group")]
        )
    rows.append(
        [callback_button("👤 Личное", "sched:import_scope", scope="personal")]
    )
    rows.append([callback_button("❌ Отмена", "sched:cancel")])
    return keyboard(rows, inline=True)


def schedule_import_files_keyboard() -> dict:
    """Сбор файлов импорта: распознать или отменить."""
    return keyboard(
        [
            [callback_button("🤖 Распознать", "sched:recognize")],
            [callback_button("❌ Отмена", "sched:cancel")],
        ],
        inline=True,
    )


def schedule_draft_keyboard(has_existing: bool = True) -> dict:
    """Предпросмотр импорта: дополнить, заменить или отменить.

    В пустой области заменять нечего: там одна кнопка сохранения, как в TG.
    """
    if has_existing:
        save_row = [
            callback_button("➕ Дополнить", "sched:confirm", mode="append"),
            callback_button("♻️ Заменить целиком", "sched:confirm", mode="replace"),
        ]
    else:
        save_row = [
            callback_button("✅ Сохранить расписание", "sched:confirm", mode="append")
        ]
    return keyboard(
        [save_row, [callback_button("❌ Отмена", "sched:cancel")]],
        inline=True,
    )


def notification_settings_keyboard(settings: dict) -> dict:
    """Настройки уведомлений: 6 рядов, 9 кнопок — ровно в лимите VK."""
    enabled = bool(settings.get("enabled"))
    overdue = bool(settings.get("include_overdue"))
    days = set(settings.get("days_before") or [])
    notify_time = settings.get("notify_time") or "19:00"
    offset = settings.get("timezone_offset_minutes")
    if not isinstance(offset, int):
        offset = 0

    def day_button(day: int) -> dict:
        mark = "✅" if day in days else "⬜"
        label = NOTIF_DAY_LABELS.get(day, f"За {day} дн.")
        return callback_button(f"{mark} {label}", "notif:day", day=day)

    return keyboard(
        [
            [
                callback_button(
                    "🔔 Уведомления: Вкл"
                    if enabled
                    else "🔕 Уведомления: Выкл",
                    "notif:toggle",
                )
            ],
            [
                callback_button(
                    "🔴 Просроченные: Вкл"
                    if overdue
                    else "⚪ Просроченные: Выкл",
                    "notif:overdue",
                )
            ],
            [
                callback_button(
                    f"⏰ Время: {notify_time}", "notif:time"
                )
            ],
            [day_button(day) for day in NOTIF_DAYS_BEFORE[:3]],
            [day_button(day) for day in NOTIF_DAYS_BEFORE[3:]],
            [
                callback_button(
                    f"🌍 Пояс: {format_timezone_label(offset)}",
                    "notif:tz",
                )
            ],
        ],
        inline=True,
    )


def format_timezone_label(offset_minutes: int) -> str:
    """Смещение от UTC: `UTC+3 (МСК)`, `UTC+5:30`."""
    try:
        offset = int(offset_minutes)
    except (TypeError, ValueError):
        offset = 0
    sign = "+" if offset >= 0 else "-"
    hours, minutes = divmod(abs(offset), 60)
    label = f"UTC{sign}{hours}"
    if minutes:
        label += f":{minutes:02d}"
    if offset == 180:
        label += " (МСК)"
    return label


def notification_time_keyboard() -> dict:
    """Пресеты времени (8) + ручной ввод + назад: 10 кнопок, 4 ряда."""
    rows: list[list[dict]] = []
    for index in range(0, len(NOTIF_TIME_PRESETS), 4):
        rows.append(
            [
                callback_button(preset, "notif:time_set", time=preset)
                for preset in NOTIF_TIME_PRESETS[index : index + 4]
            ]
        )
    rows.append(
        [callback_button("✏️ Ввести вручную", "notif:time_custom")]
    )
    rows.append([callback_button("◀ Назад", "notif:open")])
    return keyboard(rows, inline=True)


def notification_time_cancel_keyboard() -> dict:
    """Отмена ручного ввода времени."""
    return keyboard(
        [[callback_button("❌ Отмена", "notif:time")]],
        inline=True,
    )


def notification_timezone_keyboard(page: int = 0) -> dict:
    """Часовые пояса по 7 на страницу: 9 кнопок, 6 рядов.

    VK принимает не больше 10 кнопок и 6 рядов, поэтому 13 поясов TG
    укладываются в две страницы: это единственное отличие от TG.
    """
    values, page, pages = _page_slice(
        list(NOTIFICATION_TIMEZONE_OFFSETS), page, TIMEZONE_PAGE_SIZE
    )
    rows: list[list[dict]] = [
        [
            callback_button(
                format_timezone_label(minutes),
                "notif:tz_set",
                minutes=minutes,
            )
            for minutes in values[index : index + 2]
        ]
        for index in range(0, len(values), 2)
    ]
    if pages > 1:
        rows.append(_nav_row("notif:tz", page, pages))
    rows.append([callback_button("◀ Назад", "notif:open")])
    return keyboard(rows, inline=True)


def notification_digest_keyboard() -> dict:
    """Кнопки под сводкой: открыть задания или настройки."""
    return keyboard(
        [
            [
                callback_button("📋 Открыть задания", "hw:list", archive=0, page=0),
                callback_button("🔔 Настройки", "notif:open"),
            ]
        ],
        inline=True,
    )


__all__ = [
    "BTN_APP",
    "BTN_GROUP",
    "BTN_HOMEWORK",
    "BTN_NOTIFICATIONS",
    "BTN_SCHEDULE",
    "BTN_SEARCH",
    "HOMEWORK_PAGE_SIZE",
    "HOMEWORK_SCOPE_GROUP",
    "HOMEWORK_SCOPE_PERSONAL",
    "MAIN_MENU_BUTTONS",
    "MAX_INLINE_BUTTONS",
    "MAX_INLINE_ROWS",
    "MAX_MEMBER_BUTTONS",
    "NOTIF_DAY_LABELS",
    "NOTIF_DAYS_BEFORE",
    "NOTIF_TIME_PRESETS",
    "NOTIFICATION_TIMEZONE_OFFSETS",
    "PERMISSION_BUTTONS_PER_ROW",
    "POLICY_EVERYONE",
    "POLICY_OWNER_ONLY",
    "SCHEDULE_PAGE_SIZE",
    "SCHEDULE_SCOPE_EFFECTIVE",
    "SCHEDULE_SCOPE_GROUP",
    "SCHEDULE_SCOPE_LABELS",
    "SCHEDULE_SCOPE_NEXT",
    "SCHEDULE_SCOPE_PERSONAL",
    "SUBJECT_PAGE_SIZE",
    "TIMEZONE_PAGE_SIZE",
    "add_deadline_keyboard",
    "add_save_keyboard",
    "add_scope_keyboard",
    "add_subject_keyboard",
    "callback_button",
    "cancel_keyboard",
    "empty_inline_keyboard",
    "empty_keyboard",
    "format_timezone_label",
    "group_screen_keyboard",
    "homework_attachments_keyboard",
    "homework_card_keyboard",
    "homework_deadline_keyboard",
    "homework_delete_keyboard",
    "homework_edit_keyboard",
    "homework_list_keyboard",
    "keyboard",
    "leave_confirmation_keyboard",
    "main_keyboard",
    "notification_digest_keyboard",
    "notification_settings_keyboard",
    "notification_time_cancel_keyboard",
    "notification_time_keyboard",
    "notification_timezone_keyboard",
    "onboarding_keyboard",
    "open_app_button",
    "schedule_draft_keyboard",
    "schedule_import_files_keyboard",
    "schedule_import_scope_keyboard",
    "schedule_view_keyboard",
    "settings_keyboard",
    "text_button",
    "vk_invite_link",
]
