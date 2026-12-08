"""JSON-клавиатуры VK-бота.

ВК не понимает aiogram-разметку: клавиатура — обычный JSON с массивом рядов
кнопок. Нижняя клавиатура заменяет слэш-команды, inline-клавиатура несёт
`callback`-кнопки с payload.
"""

from __future__ import annotations

import json

# Тексты нижней клавиатуры — контракт с диспетчером сообщений.
BTN_HOMEWORK = "📋 Задания"
BTN_ADD_HOMEWORK = "➕ Добавить ДЗ"
BTN_SCHEDULE = "📅 Расписание"
BTN_SEARCH = "🔍 Поиск"
BTN_GROUP = "👥 Группа"
BTN_NOTIFICATIONS = "🔔 Уведомления"
BTN_APP = "📱 Приложение"

MAIN_MENU_BUTTONS = frozenset(
    {
        BTN_HOMEWORK,
        BTN_ADD_HOMEWORK,
        BTN_SCHEDULE,
        BTN_SEARCH,
        BTN_GROUP,
        BTN_NOTIFICATIONS,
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
    """Нижнее меню: разделы бота и (если задан) запуск Mini App."""
    rows = [
        [text_button(BTN_HOMEWORK), text_button(BTN_ADD_HOMEWORK)],
        [text_button(BTN_SCHEDULE), text_button(BTN_SEARCH)],
        [text_button(BTN_GROUP), text_button(BTN_NOTIFICATIONS)],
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
    """Кнопки экрана группы: QR, новый код (владельцу), уведомления, настройки, выход."""
    invite_row = [callback_button("📱 QR-код приглашения", "group:qr")]
    if is_owner:
        invite_row.append(callback_button("🔄 Новый код", "group:regen"))
    rows = [
        invite_row,
        [callback_button(BTN_NOTIFICATIONS, "section:notifications")],
    ]
    if is_owner:
        rows.append([callback_button("⚙️ Настройки группы", "group:settings")])
    rows.append([callback_button("🚪 Выйти из группы", "group:leave")])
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


__all__ = [
    "BTN_ADD_HOMEWORK",
    "BTN_APP",
    "BTN_GROUP",
    "BTN_HOMEWORK",
    "BTN_NOTIFICATIONS",
    "BTN_SCHEDULE",
    "BTN_SEARCH",
    "MAIN_MENU_BUTTONS",
    "MAX_INLINE_BUTTONS",
    "MAX_INLINE_ROWS",
    "MAX_MEMBER_BUTTONS",
    "PERMISSION_BUTTONS_PER_ROW",
    "POLICY_EVERYONE",
    "POLICY_OWNER_ONLY",
    "callback_button",
    "cancel_keyboard",
    "empty_keyboard",
    "group_screen_keyboard",
    "keyboard",
    "leave_confirmation_keyboard",
    "main_keyboard",
    "onboarding_keyboard",
    "open_app_button",
    "settings_keyboard",
    "text_button",
    "vk_invite_link",
]
