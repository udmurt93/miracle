"""JSON-клавиатуры VK-бота.

ВК не понимает aiogram-разметку: клавиатура — обычный JSON с массивом рядов
кнопок. Нижняя клавиатура заменяет слэш-команды, inline-клавиатура несёт
`callback`-кнопки с payload.
"""

from __future__ import annotations

import json

from bot_shared.labels import (
    BTN_ACTUAL,
    BTN_ADD,
    BTN_ADD_CONFIRM,
    BTN_ADD_FILE,
    BTN_ADD_LESSON,
    BTN_APPEND,
    BTN_APPLY,
    BTN_ARCHIVE,
    BTN_BACK,
    BTN_CANCEL,
    BTN_CLARIFY,
    BTN_CONFIRM,
    BTN_COPY_FROM_GROUP,
    BTN_CREATE_GROUP,
    BTN_CREATE_OWN,
    BTN_DELETE,
    BTN_DELETE_CONFIRM,
    BTN_DISCARD_CONFIRM,
    BTN_DUPLICATE_FORCE,
    BTN_DUPLICATE_SKIP,
    BTN_EDIT,
    BTN_EDIT_LESSONS,
    BTN_EDIT_MANUAL,
    BTN_FILES,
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
    BTN_MARK_DONE,
    BTN_MEMBERS,
    BTN_MODE_BIWEEKLY,
    BTN_MODE_PARITY,
    BTN_MODE_WEEKLY,
    BTN_NEW_SEARCH,
    BTN_NOTIFICATIONS,
    BTN_OPEN,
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
    BTN_UNMARK,
    BTN_YES_DELETE,
    BTN_YES_LEAVE,
    BTN_YES_REPLACE,
    BTN_YES_RESET,
)
from bot.formatting import (
    SCHEDULE_NAV_TODAY,
    SCHEDULE_WEEK_EVEN_HEADER,
    SCHEDULE_WEEK_EVERY_HEADER,
    SCHEDULE_WEEK_ODD_HEADER,
    WEEK_TYPE_EVEN,
    WEEK_TYPE_EVERY,
    WEEK_TYPE_ODD,
)

# Тексты нижней клавиатуры — контракт с диспетчером сообщений.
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
GROUP_SETTINGS_PAGE_SIZE = 5
# Владелец видит на каждого участника две кнопки (право + кик). VK разрешает
# максимум 10 кнопок и 6 рядов, поэтому таких участников на странице три:
# 6 кнопок + пагинация (2) + «Назад» = 9 кнопок и 5 рядов.
MEMBER_ACTIONS_PAGE_SIZE = 3
# Передача владения: 4 кандидата + пагинация + «Назад» = 6 рядов.
OWNER_SELECTION_PAGE_SIZE = 4
# Состав группы — обычный текст без кнопок на участника, поэтому в лимит
# клавиатуры он не упирается. Показываем до 30 человек, как в Telegram.
MEMBERS_PAGE_SIZE = 30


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
            [callback_button(BTN_CREATE_GROUP, "onboarding:create")],
            [callback_button(BTN_JOIN_BY_CODE, "onboarding:join")],
        ],
        inline=True,
    )


def onboarding_create_keyboard() -> dict:
    """Подтверждение создания группы (`onboarding.create`, раздел 10.2)."""
    return keyboard(
        [
            [callback_button(BTN_CREATE_GROUP, "onboarding:create:confirm")],
            [callback_button(BTN_CANCEL, "onboarding:create:cancel")],
        ],
        inline=True,
    )


def onboarding_join_keyboard() -> dict:
    """Отмена ввода кода возвращает в `onboarding.start` (раздел 10.3)."""
    return keyboard(
        [[callback_button(BTN_CANCEL, "onboarding:join:cancel")]],
        inline=True,
    )


def cancel_keyboard() -> dict:
    return keyboard(
        [[callback_button("❌ Отмена", "cancel")]],
        inline=True,
    )


def search_cancel_keyboard() -> dict:
    """«Отмена» на шаге поиска возвращает в главное меню (search.cancel)."""
    return keyboard(
        [[callback_button("❌ Отмена", "search:cancel")]],
        inline=True,
    )


def group_screen_keyboard(is_owner: bool) -> dict:
    """Кнопки корневой карточки группы: участники, QR, уведомления, роль."""
    rows = [
        [callback_button(BTN_MEMBERS, "group:members")],
        [
            callback_button(BTN_QR, "group:qr"),
            callback_button(BTN_NOTIFICATIONS, "section:notifications"),
        ],
    ]
    if is_owner:
        rows.append([callback_button(BTN_SETTINGS, "group:settings")])
    else:
        rows.append([callback_button(BTN_LEAVE_GROUP, "group:leave")])
    return keyboard(rows, inline=True)


def members_keyboard(
    members: list[dict] | None = None,
    page: int = 0,
    pages: int = 1,
    *,
    is_owner: bool = False,
) -> dict:
    """Состав: пагинация и «Назад»; владельцу — права и кик на участника.

    На каждого участника две кнопки, поэтому на странице их три: иначе VK
    упрётся в лимит 10 кнопок / 6 рядов.
    """
    members = members or []
    page_size = MEMBER_ACTIONS_PAGE_SIZE if is_owner else MEMBERS_PAGE_SIZE
    pages = max(1, pages)
    page = max(0, min(page, pages - 1))
    start = page * page_size
    page_members = members[start : start + page_size]

    rows: list[list[dict]] = []
    if is_owner:
        for member in page_members:
            if member.get("is_owner"):
                continue
            target = _member_platform(member)
            if target is None:
                continue
            platform, user_id = target
            can_post = bool(member.get("can_post"))
            marker = "✅" if can_post else "🚫"
            rows.append(
                [
                    callback_button(
                        f"{marker} {_member_label(member)}",
                        "members:perm",
                        platform=platform,
                        user_id=user_id,
                        can_post=not can_post,
                        page=page,
                    ),
                    callback_button(
                        "🗑 Удалить",
                        "members:kick",
                        platform=platform,
                        user_id=user_id,
                        page=page,
                    ),
                ]
            )
    if pages > 1:
        rows.append(_nav_row("group:members", page, pages))
    rows.append([callback_button(BTN_BACK, "group:back")])
    return keyboard(rows, inline=True)


def leave_confirmation_keyboard() -> dict:
    return keyboard(
        [
            [
                callback_button(BTN_YES_LEAVE, "leave:confirm"),
                callback_button(BTN_CANCEL, "leave:cancel"),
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


def settings_keyboard(
    members: list[dict], posting_policy: str, page: int = 0
) -> dict:
    """Настройки: массовые права, передача владения, выход и «Назад».

    Права каждого участника и кик переехали на экран «Участники»: там на
    каждого есть своя пара кнопок, а здесь остаются действия над всей группой.
    """
    total = len(members)
    can_post_count = sum(
        1
        for member in members
        if member.get("is_owner") or member.get("can_post")
    )
    all_have = total > 0 and can_post_count == total
    if all_have:
        mass_label = "🚫 Забрать права у всех"
        mass_policy = POLICY_OWNER_ONLY
    else:
        mass_label = "✅ Выдать права всем"
        mass_policy = POLICY_EVERYONE

    rows = [
        [
            callback_button(
                mass_label,
                "settings:policy",
                policy=mass_policy,
                page=0,
            )
        ],
        [callback_button("👑 Передать владение", "settings:owner", page=0)],
        [callback_button(BTN_LEAVE_GROUP, "group:leave")],
        [callback_button(BTN_BACK, "group:back")],
    ]
    return keyboard(rows, inline=True)


def member_kick_keyboard(platform: str, user_id: int, page: int = 0) -> dict:
    """Подтверждение удаления участника из группы."""
    return keyboard(
        [
            [
                callback_button(
                    "🗑 Удалить",
                    "members:kick_confirm",
                    platform=platform,
                    user_id=user_id,
                    page=page,
                ),
                callback_button(BTN_CANCEL, "group:members", page=page),
            ]
        ],
        inline=True,
    )


def owner_selection_keyboard(members: list[dict], page: int = 0) -> dict:
    """Кнопки выбора нового владельца: по одной на участника + пагинация."""
    candidates = [member for member in members if not member.get("is_owner")]
    pages = max(
        1,
        (len(candidates) + OWNER_SELECTION_PAGE_SIZE - 1)
        // OWNER_SELECTION_PAGE_SIZE,
    )
    page = max(0, min(page, pages - 1))
    start = page * OWNER_SELECTION_PAGE_SIZE
    page_members = candidates[start : start + OWNER_SELECTION_PAGE_SIZE]

    rows: list[list[dict]] = []
    for member in page_members:
        target = _member_platform(member)
        if target is None:
            continue
        platform, user_id = target
        rows.append(
            [
                callback_button(
                    f"👑 {_member_label(member)}",
                    "settings:owner_pick",
                    platform=platform,
                    user_id=user_id,
                    page=page,
                )
            ]
        )
    if pages > 1:
        rows.append(_nav_row("settings:owner", page, pages))
    rows.append([callback_button(BTN_BACK, "group:settings")])
    return keyboard(rows, inline=True)


def owner_confirmation_keyboard(member: dict, page: int = 0) -> dict:
    """«Передать / Отмена» для выбранного нового владельца."""
    target = _member_platform(member)
    rows: list[list[dict]] = []
    if target is not None:
        platform, user_id = target
        rows.append(
            [
                callback_button(
                    "👑 Передать",
                    "settings:owner_confirm",
                    platform=platform,
                    user_id=user_id,
                    page=page,
                ),
                callback_button(BTN_CANCEL, "settings:owner", page=page),
            ]
        )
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


def vk_invite_link(vk_group_id: int | None, invite_code: str) -> str:
    """Ссылка приглашения в VK-бота: `write-<id>?ref=join_<CODE>`.

    `ref` вернётся в первом сообщении (`message_new`), поэтому бот вступит
    в группу автоматически. Mini App для приглашения не используется.
    """
    code = (invite_code or "").strip()
    if not vk_group_id or not code:
        return ""
    return f"https://vk.com/write-{vk_group_id}?ref=join_{code}"


# --- Шаг 27.4: задания, расписание и уведомления ---
#
# VK разрешает не больше 10 кнопок и 6 рядов. Список режем на страницы по
# пять заданий: каждая строка-задание ведёт в карточку, а действия над
# заданием живут только в карточке (`docs/BOT_UX.md`, 7.1, 12.3).
# Пять заданий (3 ряда) + действия + пагинация = 10 кнопок и 5 рядов.

HOMEWORK_PAGE_SIZE = 5
SCHEDULE_PAGE_SIZE = 8
SCHEDULE_DAY_PAGE_SIZE = 5
TIMEZONE_PAGE_SIZE = 7

HOMEWORK_SCOPE_GROUP = "group"
HOMEWORK_SCOPE_PERSONAL = "personal"

SCHEDULE_SCOPE_EFFECTIVE = "effective"
SCHEDULE_SCOPE_GROUP = "group"
SCHEDULE_SCOPE_PERSONAL = "personal"
SCHEDULE_SCOPE_LABELS = {
    SCHEDULE_SCOPE_EFFECTIVE: "🔄 Действующее",
    SCHEDULE_SCOPE_GROUP: BTN_SCOPE_GROUP,
    SCHEDULE_SCOPE_PERSONAL: BTN_SCOPE_PERSONAL,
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
    """Ряд «◀ / ▶»; на краях списка лишняя стрелка не показывается."""
    row: list[dict] = []
    if page > 0:
        row.append(callback_button("◀", command, page=page - 1, **extra))
    if page + 1 < pages:
        row.append(callback_button("▶", command, page=page + 1, **extra))
    return row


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
    source: str = "list",
) -> dict:
    """Список заданий: 5 строк-заданий + пагинация.

    Каждая строка — одна кнопка «📋 N. …», открывающая карточку: действий
    над заданием в списке нет (раздел 7.1). Пять заданий занимают три ряда,
    ещё ряд — действия, ещё ряд — пагинация: ровно лимит VK 10/6.

    `show_controls=False` — режим результатов поиска: вместо
    добавить/сортировка/архив внизу «🔍 Новый запрос» и «◀️ Назад».
    `source` сохраняется в payload, чтобы «Назад» из карточки вернул в
    результаты поиска, а не в общий список.
    """
    if sort_by not in ("subject", "deadline"):
        sort_by = "deadline"
    visible, page, pages = _page_slice(items, page, HOMEWORK_PAGE_SIZE)
    archive_flag = 1 if include_archived else 0
    rows: list[list[dict]] = []

    start = page * HOMEWORK_PAGE_SIZE
    item_buttons = []
    for offset, item in enumerate(visible, start=1):
        label = _short(item.get("description") or "Без описания", 30)
        item_buttons.append(
            callback_button(
                f"📋 {start + offset}. {label}",
                "hw:card",
                id=int(item["id"]),
                archive=archive_flag,
                sort=sort_by,
                page=page,
                source=source,
            )
        )
    # По две кнопки в ряд: 5 заданий = 3 ряда из бюджета VK.
    rows.extend(
        item_buttons[index : index + 2]
        for index in range(0, len(item_buttons), 2)
    )

    if show_controls:
        target = "subject" if sort_by == "deadline" else "deadline"
        sort_label = (
            "📚 По предметам" if sort_by == "deadline" else "🔥 По срочности"
        )
        rows.append(
            [
                callback_button(
                    BTN_ADD,
                    "homework.add.start",
                ),
                callback_button(
                    sort_label,
                    "hw:sort",
                    sort=target,
                    archive=archive_flag,
                    page=0,
                ),
                callback_button(
                    BTN_ACTUAL if include_archived else BTN_ARCHIVE,
                    "hw:archive",
                    archive=0 if include_archived else 1,
                    sort=sort_by,
                    page=0,
                ),
            ]
        )
    else:
        rows.append(
            [
                callback_button(BTN_NEW_SEARCH, "search:new"),
                callback_button(BTN_BACK, "search:back"),
            ]
        )

    if pages > 1:
        rows.append(
            [
                callback_button(
                    "◀",
                    "hw:list" if show_controls else "search:page",
                    archive=archive_flag,
                    sort=sort_by,
                    page=max(0, page - 1),
                ),
                callback_button(
                    "▶",
                    "hw:list" if show_controls else "search:page",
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
    source: str = "list",
) -> dict:
    """Карточка задания: 5 кнопок в 3 ряда (раздел 12.3).

    Набор одинаков с TG: отметка, файлы, правка, удаление, назад. Правка и
    удаление видны только при `can_edit`. Контекст списка уходит в payload,
    чтобы «Назад» вернул на ту же страницу, сортировку и фильтр.
    """
    completed = _is_completed(item, user_id)
    item_id = int(item["id"])
    rows: list[list[dict]] = [
        [
            callback_button(
                BTN_UNMARK if completed else BTN_MARK_DONE,
                "hw:toggle",
                id=item_id,
                archive=archive,
                sort=sort_by,
                page=page,
                view="card",
                source=source,
            )
        ]
    ]
    files_button = callback_button(
        BTN_FILES,
        "hw:files",
        id=item_id,
        archive=archive,
        sort=sort_by,
        page=page,
        source=source,
    )
    back_button = callback_button(
        BTN_BACK,
        "hw:back",
        archive=archive,
        sort=sort_by,
        page=page,
        source=source,
    )
    if item.get("can_edit"):
        rows.append(
            [
                files_button,
                callback_button(
                    "✏️ Изменить",
                    "homework.edit.start",
                    id=item_id,
                    archive=archive,
                    sort=sort_by,
                    page=page,
                    source=source,
                ),
            ]
        )
        rows.append(
            [
                callback_button("🗑 Удалить", "hw:delete", id=item_id),
                back_button,
            ]
        )
    else:
        rows.append([files_button, back_button])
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


def homework_edit_prompt_keyboard(item_id: int, token: str) -> dict:
    """Приглашение к LLM-правке: ручной fallback и отмена."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_EDIT_MANUAL,
                    "homework.edit.manual",
                    id=item_id,
                    token=token,
                )
            ],
            [
                callback_button(
                    BTN_CANCEL,
                    "homework.edit.preview.cancel",
                    id=item_id,
                    token=token,
                )
            ],
        ],
        inline=True,
    )


def homework_edit_clarification_keyboard(item_id: int, token: str) -> dict:
    """Один уточняющий вопрос: ответ текстом, выход — ручной fallback/отмена."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_EDIT_MANUAL,
                    "homework.edit.manual",
                    id=item_id,
                    token=token,
                )
            ],
            [
                callback_button(
                    BTN_CANCEL,
                    "homework.edit.preview.cancel",
                    id=item_id,
                    token=token,
                )
            ],
        ],
        inline=True,
    )


def homework_edit_preview_keyboard(
    item_id: int, token: str, *, has_changes: bool
) -> dict:
    """Preview правки: применить/уточнить/назад/отмена."""
    rows: list[list[dict]] = []
    if has_changes:
        rows.append(
            [
                callback_button(
                    BTN_APPLY,
                    "homework.edit.preview.apply",
                    id=item_id,
                    token=token,
                ),
                callback_button(
                    BTN_CLARIFY,
                    "homework.edit.preview.clarify",
                    id=item_id,
                    token=token,
                ),
            ]
        )
    rows.append(
        [
            callback_button(
                BTN_BACK,
                "homework.edit.preview.back",
                id=item_id,
                token=token,
            ),
            callback_button(
                BTN_CANCEL,
                "homework.edit.preview.cancel",
                id=item_id,
                token=token,
            ),
        ]
    )
    return keyboard(rows, inline=True)


def homework_edit_manual_keyboard(item_id: int, token: str) -> dict:
    """Ручной fallback правки: поля, без срока, назад и отмена."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_MANUAL_SUBJECT,
                    "homework.edit.manual.subject",
                    id=item_id,
                    token=token,
                ),
                callback_button(
                    BTN_MANUAL_DESCRIPTION,
                    "homework.edit.manual.description",
                    id=item_id,
                    token=token,
                ),
            ],
            [
                callback_button(
                    BTN_MANUAL_DEADLINE,
                    "homework.edit.manual.deadline",
                    id=item_id,
                    token=token,
                ),
                callback_button(
                    BTN_MANUAL_NO_DEADLINE,
                    "homework.edit.manual.deadline.none",
                    id=item_id,
                    token=token,
                ),
            ],
            [
                callback_button(
                    BTN_BACK,
                    "homework.edit.preview.back",
                    id=item_id,
                    token=token,
                ),
                callback_button(
                    BTN_CANCEL,
                    "homework.edit.preview.cancel",
                    id=item_id,
                    token=token,
                ),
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


def homework_attachments_keyboard(
    item: dict,
    *,
    from_card: bool = False,
    archive: int = 0,
    sort_by: str = "deadline",
    page: int = 0,
    source: str = "list",
) -> dict:
    """Экран вложений: по две кнопки удаления в ряд + добавить/назад.

    `from_card=True` — экран открыт из карточки задания: удаление идёт через
    `hw:files_del`, добавление — `hw:files_add`, «Назад» ведёт в карточку с
    сохранённым контекстом. Без этого — прежний edit-flow.
    """
    item_id = int(item["id"])
    attachments = list(item.get("attachments") or [])
    editable = True if not from_card else bool(item.get("can_edit"))
    delete_command = "hw:files_del" if from_card else "hw:att_delete"
    context = {
        "archive": archive,
        "sort": sort_by,
        "page": page,
        "source": source,
    }
    buttons = [
        callback_button(
            f"❌ {_short(attachment.get('mime_type') or 'файл', 18)}",
            delete_command,
            id=item_id,
            att=int(attachment["id"]),
            **(context if from_card else {}),
        )
        for attachment in attachments
    ]
    rows: list[list[dict]] = []
    if editable:
        rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
        rows.append(
            [
                callback_button(
                    BTN_ADD_FILE,
                    "hw:files_add" if from_card else "hw:att_add",
                    id=item_id,
                    **(context if from_card else {}),
                )
            ]
        )
    if from_card:
        rows.append(
            [
                callback_button(
                    BTN_BACK, "hw:files_back", id=item_id, **context
                )
            ]
        )
    else:
        rows.append([callback_button(BTN_BACK, "hw:edit_back", id=item_id)])
    return keyboard(rows, inline=True)


def homework_delete_keyboard(
    item_id: int,
    *,
    archive: int = 0,
    sort_by: str = "deadline",
    page: int = 0,
    source: str = "list",
    with_context: bool = False,
) -> dict:
    """Подтверждение удаления: необратимо, поэтому явный выбор."""
    extra = (
        {"archive": archive, "sort": sort_by, "page": page, "source": source}
        if with_context
        else {}
    )
    return keyboard(
        [
            [
                callback_button(
                    BTN_YES_DELETE, "hw:delete_yes", id=int(item_id), **extra
                ),
                callback_button(BTN_CANCEL, "hw:delete_no", id=int(item_id), **extra),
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

    Набор повторяет TG: для дубликата — «Не добавлять» и «Добавить всё равно»,
    для обычного черновика — «✅ Подтвердить» и «❌ Отмена». Переключатель
    области виден только участнику с правом публикации.
    """
    rows: list[list[dict]] = []
    if can_toggle_scope:
        label = (
            "👥 Сделать групповым"
            if scope == HOMEWORK_SCOPE_PERSONAL
            else "👤 Сделать личным"
        )
        rows.append([callback_button(label, "homework.add.preview.scope")])

    if is_duplicate:
        rows.append(
            [
                callback_button(
                    BTN_DUPLICATE_SKIP,
                    "homework.add.preview.duplicate.skip",
                )
            ]
        )
        rows.append(
            [
                callback_button(
                    BTN_DUPLICATE_FORCE,
                    "homework.add.preview.duplicate.force",
                )
            ]
        )
        rows.append(
            [
                callback_button(BTN_CLARIFY, "homework.add.preview.clarify"),
                callback_button(BTN_CANCEL, "homework.add.preview.cancel"),
            ]
        )
    else:
        rows.append(
            [
                callback_button(BTN_CONFIRM, "homework.add.preview.confirm"),
                callback_button(BTN_CANCEL, "homework.add.preview.cancel"),
            ]
        )
        rows.append(
            [callback_button(BTN_CLARIFY, "homework.add.preview.clarify")]
        )
    return keyboard(rows, inline=True)


def homework_manual_keyboard(
    *,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> dict:
    """Ручное заполнение нового ДЗ: 6 кнопок, 4 ряда — в лимите VK 10/6."""
    rows: list[list[dict]] = []
    if can_toggle_scope:
        label = (
            "👥 Сделать групповым"
            if scope == HOMEWORK_SCOPE_PERSONAL
            else "👤 Сделать личным"
        )
        rows.append([callback_button(label, "homework.add.preview.scope")])
    rows.append(
        [
            callback_button(BTN_MANUAL_SUBJECT, "homework.add.manual.subject"),
            callback_button(
                BTN_MANUAL_DESCRIPTION, "homework.add.manual.description"
            ),
        ]
    )
    rows.append(
        [
            callback_button(BTN_MANUAL_DEADLINE, "homework.add.manual.deadline"),
            callback_button(
                BTN_MANUAL_NO_DEADLINE, "homework.add.manual.deadline.none"
            ),
        ]
    )
    rows.append(
        [
            callback_button(BTN_CONFIRM, "homework.add.preview.confirm"),
            callback_button(BTN_CANCEL, "homework.add.preview.cancel"),
        ]
    )
    return keyboard(rows, inline=True)


def homework_add_prompt_keyboard() -> dict:
    """«❌ Отмена» на приглашении прислать задание — выход в список."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_CANCEL, "homework.add.preview.cancel"
                )
            ]
        ],
        inline=True,
    )


def homework_manual_cancel_keyboard() -> dict:
    """«❌ Отмена» на шаге ввода поля ручного черновика."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_CANCEL, "homework.add.preview.cancel"
                )
            ]
        ],
        inline=True,
    )


def homework_edit_cancel_keyboard(homework_id: int) -> dict:
    """«❌ Отмена» шага правки ДЗ: назад в карточку или меню правки.

    Раньше общий `cancel_keyboard` уводил в главное меню, теряя задание —
    TG в этой ситуации возвращает на родительский экран (Шаг 29.15).
    """
    return keyboard(
        [
            [
                callback_button(
                    BTN_CANCEL, "hw:edit_cancel", id=int(homework_id)
                )
            ]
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


def _schedule_tab_rows(active: str, scope: str = SCHEDULE_SCOPE_GROUP) -> list[list[dict]]:
    """Два ряда вкладок; активная выделена «• ... •»."""
    return [
        [
            callback_button(
                (
                    f"• {SCHEDULE_NAV_LABELS[tab]} •"
                    if tab == active
                    else SCHEDULE_NAV_LABELS[tab]
                ),
                "sched:view",
                view=tab,
                scope=scope,
            )
            for tab in tab_row
        ]
        for tab_row in SCHEDULE_NAV_ROWS
    ]


def _schedule_scope_row(active: str, scope: str) -> list[dict]:
    """Явный переключатель области просмотра (раздел 6.2)."""
    return [
        callback_button(BTN_SCOPE_GROUP, "sched:scope", scope="group", view=active),
        callback_button(
            BTN_SCOPE_PERSONAL, "sched:scope", scope="personal", view=active
        ),
    ]


def schedule_view_keyboard(
    *,
    active: str = SCHEDULE_NAV_TODAY,
    scope: str = SCHEDULE_SCOPE_GROUP,
    page: int = 1,
    pages: int = 1,
) -> dict:
    """Просмотр расписания: вкладки, область и вход в настройку.

    Как в Telegram: две вкладки в ряду, активная выделена «• ... •», затем
    переключатель `👥 Общее` / `👤 Личное` и «⚙️ Настроить».
    """
    if active not in SCHEDULE_NAV_LABELS:
        active = SCHEDULE_NAV_TODAY
    rows = _schedule_tab_rows(active, scope)
    rows.append(_schedule_scope_row(active, scope))
    if pages > 1:
        page_row: list[dict] = []
        if page > 1:
            page_row.append(
                callback_button(
                    "◀️ Стр.",
                    "sched:page",
                    view=active,
                    scope=scope,
                    page=page - 1,
                )
            )
        if page < pages:
            page_row.append(
                callback_button(
                    "Стр. ▶️",
                    "sched:page",
                    view=active,
                    scope=scope,
                    page=page + 1,
                )
            )
        if page_row:
            rows.append(page_row)
    rows.append([callback_button("⚙️ Настроить", "sched:cfg")])
    return keyboard(rows, inline=True)


def schedule_empty_keyboard(
    *,
    active: str,
    scope: str,
    has_group: bool,
    has_personal: bool,
) -> dict:
    """Пустая область просмотра: вкладки, область и действия (раздел 6.4)."""
    if active not in SCHEDULE_NAV_LABELS:
        active = SCHEDULE_NAV_TODAY
    rows = _schedule_tab_rows(active, scope)
    rows.append(_schedule_scope_row(active, scope))
    if scope == SCHEDULE_SCOPE_PERSONAL and not has_personal:
        personal_row: list[dict] = []
        if has_group:
            personal_row.append(
                callback_button(BTN_COPY_FROM_GROUP, "sched:copy")
            )
        personal_row.append(
            callback_button(
                BTN_CREATE_OWN, "sched:cfg_scope", scope="personal"
            )
        )
        rows.append(personal_row)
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
        rows.append([callback_button("◀️ Назад", "sched:back")])
    return keyboard(rows, inline=True)


def schedule_manage_keyboard(
    scope: str,
    *,
    has_group: bool,
    has_personal: bool,
    schedule_mode: str,
    is_owner: bool = True,
) -> dict:
    """Меню настройки области: переключатель области и основные действия."""
    rows: list[list[dict]] = []

    if is_owner:
        scope_row: list[dict] = []
        for value, label in (
            ("group", BTN_SCOPE_GROUP),
            ("personal", BTN_SCOPE_PERSONAL),
        ):
            text = f"• {label} •" if value == scope else label
            scope_row.append(
                callback_button(text, "sched:cfg_scope", scope=value)
            )
        rows.append(scope_row)

    rows.append(
        [
            callback_button(
                BTN_EDIT_LESSONS, "sched:edit", scope=scope
            )
        ]
    )
    rows.append(
        [
            callback_button(
                BTN_IMPORT, "sched:imp_start", scope=scope
            )
        ]
    )

    if scope == SCHEDULE_SCOPE_PERSONAL:
        if not has_personal and has_group:
            rows.insert(
                1 if is_owner else 0,
                [callback_button(BTN_COPY_FROM_GROUP, "sched:copy")],
            )
        if has_personal:
            rows.append(
                [callback_button(BTN_RESET, "sched:clear")]
            )
    else:
        # Единственный вход в режим/чётность; в личной области его нет.
        rows.append(
            [callback_button(BTN_MODE_PARITY, "sched:mode_open")]
        )
    rows.append([callback_button(BTN_BACK, "sched:back")])
    return keyboard(rows, inline=True)


def schedule_mode_keyboard() -> dict:
    """Выбор режима недели: одна / две недели и отмена."""
    return keyboard(
        [
            [
                callback_button(BTN_MODE_WEEKLY, "sched:mode", mode="weekly"),
                callback_button(BTN_MODE_BIWEEKLY, "sched:mode", mode="biweekly"),
            ],
            [callback_button(BTN_CANCEL, "sched:mode_cancel")],
        ],
        inline=True,
    )


def schedule_clear_confirm_keyboard() -> dict:
    """Подтверждение сброса личного расписания (раздел 13.2)."""
    return keyboard(
        [
            [callback_button(BTN_YES_RESET, "sched:clear_ok")],
            [callback_button(BTN_CANCEL, "sched:clear_cancel")],
        ],
        inline=True,
    )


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
    entries: list[dict],
    *,
    scope: str,
    weekday: int,
    page: int = 0,
    pages: int = 1,
) -> dict:
    """Экран правки дня: удаление видимых пар, добавление, заполнение, назад.

    VK разрешает 10 кнопок и 6 рядов. На странице не больше 5 пар: кнопки
    удаления идут по две в ряд (3 ряда), затем действия (добавить/заполнить)
    и навигация (назад и страницы). Кнопки добавления и назад остаются на
    каждой странице.
    """
    rows: list[list[dict]] = []
    visible = entries[:SCHEDULE_DAY_PAGE_SIZE]
    for index in range(0, len(visible), 2):
        row: list[dict] = []
        for entry in visible[index : index + 2]:
            subject = _short(entry.get("subject") or "", 20)
            suffix = {"odd": " (нечёт)", "even": " (чёт)"}.get(
                str(entry.get("week_type") or ""), ""
            )
            row.append(
                callback_button(
                    f"🗑 {subject}{suffix}",
                    "sched:del",
                    scope=scope,
                    weekday=weekday,
                    id=entry.get("id"),
                    page=page,
                )
            )
        rows.append(row)
    rows.append(
        [
            callback_button(
                BTN_ADD_LESSON, "sched:add", scope=scope, weekday=weekday
            ),
            callback_button(
                BTN_FILL_DAY, "sched:fill", scope=scope, weekday=weekday
            ),
        ]
    )
    nav_row: list[dict] = []
    if page > 0:
        nav_row.append(
            callback_button(
                "◀", "sched:eday", scope=scope, weekday=weekday, page=page - 1
            )
        )
    nav_row.append(
        callback_button(
            BTN_BACK, "sched:cfg_scope", scope=scope
        )
    )
    if page + 1 < pages:
        nav_row.append(
            callback_button(
                "▶", "sched:eday", scope=scope, weekday=weekday, page=page + 1
            )
        )
    rows.append(nav_row)
    return keyboard(rows, inline=True)


def schedule_delete_confirm_keyboard(
    scope: str, entry_id: int, weekday: int, *, page: int = 0
) -> dict:
    """✅ Удалить / ❌ Отмена на том же экране дня."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_DELETE_CONFIRM,
                    "sched:del_ok",
                    scope=scope,
                    weekday=weekday,
                    id=entry_id,
                    page=page,
                )
            ],
            [
                callback_button(
                    BTN_CANCEL,
                    "sched:del_cancel",
                    scope=scope,
                    weekday=weekday,
                    page=page,
                )
            ],
        ],
        inline=True,
    )


def schedule_day_fill_preview_keyboard(scope: str, weekday: int) -> dict:
    """✅ Добавить / ❌ Отмена для предпросмотра заполнения дня."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_ADD_CONFIRM,
                    "sched:fill_confirm",
                    scope=scope,
                    weekday=weekday,
                )
            ],
            [
                callback_button(
                    BTN_CANCEL,
                    "sched:fill_cancel",
                    scope=scope,
                    weekday=weekday,
                )
            ],
        ],
        inline=True,
    )


def schedule_week_type_keyboard(scope: str, weekday: int) -> dict:
    """Явный выбор чётности новой пары в режиме двух недель."""
    return keyboard(
        [
            [
                callback_button(
                    SCHEDULE_WEEK_EVERY_HEADER,
                    "sched:wtype",
                    scope=scope,
                    weekday=weekday,
                    week_type=WEEK_TYPE_EVERY,
                )
            ],
            [
                callback_button(
                    SCHEDULE_WEEK_EVEN_HEADER,
                    "sched:wtype",
                    scope=scope,
                    weekday=weekday,
                    week_type=WEEK_TYPE_EVEN,
                )
            ],
            [
                callback_button(
                    SCHEDULE_WEEK_ODD_HEADER,
                    "sched:wtype",
                    scope=scope,
                    weekday=weekday,
                    week_type=WEEK_TYPE_ODD,
                )
            ],
            [callback_button(BTN_CANCEL, "sched:add_cancel")],
        ],
        inline=True,
    )


def schedule_add_cancel_keyboard() -> dict:
    """Отмена ввода пар дня."""
    return keyboard(
        [[callback_button("❌ Отмена", "sched:add_cancel")]], inline=True
    )


def schedule_parity_keyboard() -> dict:
    """Чётность идущей недели при включении режима «две недели»."""
    return keyboard(
        [
            [callback_button(f"1️⃣ {BTN_PARITY_ODD}", "sched:parity", parity="odd")],
            [callback_button(f"2️⃣ {BTN_PARITY_EVEN}", "sched:parity", parity="even")],
            [callback_button(BTN_CANCEL, "sched:parity_cancel")],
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


def _import_scope_row(scope: str, can_edit_group: bool) -> list[dict]:
    """Переключатель области прямо на экране импорта (раздел 6.5)."""
    values = (
        (("group", BTN_SCOPE_GROUP), ("personal", BTN_SCOPE_PERSONAL))
        if can_edit_group
        else (("personal", BTN_SCOPE_PERSONAL),)
    )
    row: list[dict] = []
    for value, label in values:
        text = f"• {label} •" if value == scope else label
        row.append(
            callback_button(text, "sched:import_scope", scope=value)
        )
    return row


def schedule_import_input_keyboard(scope: str, can_edit_group: bool) -> dict:
    """Экран ввода импорта: область и отмена.

    Источник распознаётся сразу после сообщения, как в TG: отдельной кнопки
    «Распознать» нет.
    """
    return keyboard(
        [
            _import_scope_row(scope, can_edit_group),
            [callback_button(BTN_CANCEL, "sched:cancel")],
        ],
        inline=True,
    )


def schedule_draft_keyboard(has_existing: bool = True) -> dict:
    """Предпросмотр импорта: дополнить, заменить или отбросить.

    В пустой области заменять нечего: там одна кнопка сохранения, как в TG.
    «Назад» и «Отмена» не теряют распознанное молча: оба спрашивают, отбросить
    ли черновик.
    """
    if has_existing:
        save_row = [
            callback_button(BTN_APPEND, "sched:confirm", mode="append"),
            callback_button(BTN_REPLACE_ALL, "sched:replace"),
        ]
    else:
        save_row = [
            callback_button(BTN_IMPORT_SAVE, "sched:confirm", mode="append")
        ]
    return keyboard(
        [
            save_row,
            [callback_button(BTN_BACK, "sched:discard")],
            [callback_button(BTN_CANCEL, "sched:discard")],
        ],
        inline=True,
    )


def schedule_import_replace_keyboard() -> dict:
    """Подтверждение замены расписания целиком (раздел 13.2)."""
    return keyboard(
        [
            [callback_button(BTN_YES_REPLACE, "sched:replace_ok")],
            [callback_button(BTN_CANCEL, "sched:replace_cancel")],
        ],
        inline=True,
    )


def schedule_import_discard_keyboard() -> dict:
    """Подтверждение отбрасывания распознанного черновика."""
    return keyboard(
        [
            [callback_button(BTN_DISCARD_CONFIRM, "sched:discard_ok")],
            [callback_button(BTN_CANCEL, "sched:discard_cancel")],
        ],
        inline=True,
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


def notification_settings_keyboard(settings: dict) -> dict:
    """Настройки уведомлений: 4 ряда, 6 кнопок — с запасом в лимите VK."""
    enabled = bool(settings.get("enabled"))
    overdue = bool(settings.get("include_overdue"))
    lead_days = settings.get("lead_days")
    if not isinstance(lead_days, int):
        lead_days = 1
    notify_time = settings.get("notify_time") or "19:00"
    offset = settings.get("timezone_offset_minutes")
    if not isinstance(offset, int):
        offset = 0

    return keyboard(
        [
            [
                callback_button(
                    "🔔 Уведомления: Вкл"
                    if enabled
                    else "🔕 Уведомления: Выкл",
                    "notif:toggle",
                ),
                callback_button(
                    "🔴 Просроченные: Вкл"
                    if overdue
                    else "⚪ Просроченные: Выкл",
                    "notif:overdue",
                ),
            ],
            [
                callback_button(f"⏰ Время: {notify_time}", "notif:time"),
                callback_button(
                    f"📆 Начинать {_lead_days_label(lead_days)}",
                    "notif:lead_days",
                ),
            ],
            [
                callback_button(
                    f"🌍 Пояс: {format_timezone_label(offset)}",
                    "notif:tz",
                )
            ],
            [callback_button(BTN_BACK, "group:back")],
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
    rows.append([callback_button(BTN_BACK, "notif:open")])
    return keyboard(rows, inline=True)


def notification_time_cancel_keyboard() -> dict:
    """Отмена ручного ввода времени или числа дней."""
    return keyboard(
        [[callback_button(BTN_CANCEL, "notif:open")]],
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
    rows.append([callback_button(BTN_BACK, "notif:open")])
    return keyboard(rows, inline=True)


def notification_digest_keyboard() -> dict:
    """Под сводкой — только вход в задания; настройки живут в карточке группы."""
    return keyboard(
        [
            [
                callback_button(
                    BTN_OPEN_HOMEWORK, "hw:list", archive=0, page=0
                )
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
    "SCHEDULE_DAY_PAGE_SIZE",
    "SCHEDULE_SCOPE_EFFECTIVE",
    "SCHEDULE_SCOPE_GROUP",
    "SCHEDULE_SCOPE_LABELS",
    "SCHEDULE_SCOPE_NEXT",
    "SCHEDULE_SCOPE_PERSONAL",
    "TIMEZONE_PAGE_SIZE",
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
    "homework_edit_cancel_keyboard",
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
