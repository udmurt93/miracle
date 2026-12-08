"""Plain-text форматтеры VK-бота.

ВК не рендерит HTML/Markdown, поэтому все сообщения — обычный текст. Функции
чистые: принимают ответы бэкенда и возвращают строки, чтобы их можно было
тестировать без сети и Long Poll.
"""

from __future__ import annotations

from vk_bot.keyboards import MAX_MEMBER_BUTTONS, POLICY_EVERYONE, vk_invite_link

GROUP_CARD_HEADER = "👥 Группа"
GROUP_NAME_FALLBACK = "без названия"
MEMBERS_HEADER_TEMPLATE = "Участники ({count}):"

ROLE_OWNER = "👑 владелец"
ROLE_CAN_POST = "✏️ может добавлять ДЗ"
ROLE_MEMBER = "участник"

NOT_IN_GROUP_TEXT = "Вы не в группе."
ONBOARDING_TEXT = "У вас ещё нет группы. Создайте свою или войдите по коду."
MENU_HINT_TEXT = "Меню с разделами — всегда внизу 👇"
HELP_TEXT = (
    "Miracle — трекер домашних заданий.\n\n"
    "Что умею:\n"
    "• /start — начало и меню\n"
    "• 👥 Группа — приглашение, участники и настройки\n"
    "• /join КОД — войти в группу по коду\n"
    "• /leave — выйти из группы\n"
    "• /cancel или «Отмена» — сбросить текущее действие\n\n"
    "Задания и расписание подключаются в следующем обновлении."
)
GROUP_NAME_PROMPT = (
    "Как назвать группу? Пришлите название одним сообщением."
)
INVITE_CODE_PROMPT = (
    "Пришлите код приглашения одним сообщением или отправьте /cancel."
)
CANCELLED_TEXT = "Действие отменено."
NOT_OWNER_TEXT = "Настройки доступны только владельцу группы."
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
LEAVE_CANCELLED_TEXT = "Выход отменён."
LEFT_GROUP_TEXT = "Вы вышли из группы."


def posting_policy_text(policy: str) -> str:
    if policy == POLICY_EVERYONE:
        return "публиковать могут все участники"
    return "публикует только владелец"


def member_name(member: dict) -> str:
    """Имя участника: имя, @username, full_name, `TG #id` / `VK #id`."""
    first_name = (member.get("first_name") or "").strip()
    username = (member.get("username") or "").strip().lstrip("@")
    if first_name and username:
        return f"{first_name} (@{username})"
    if first_name:
        return first_name
    if username:
        return f"@{username}"
    full_name = (member.get("full_name") or "").strip()
    if full_name:
        return full_name
    if member.get("telegram_user_id") is not None:
        return f"TG #{member['telegram_user_id']}"
    if member.get("vk_user_id") is not None:
        return f"VK #{member['vk_user_id']}"
    return "Участник"


def member_role(member: dict) -> str:
    if member.get("is_owner"):
        return ROLE_OWNER
    if member.get("can_post"):
        return ROLE_CAN_POST
    return ROLE_MEMBER


def group_name(status: dict) -> str:
    return (status.get("name") or "").strip() or GROUP_NAME_FALLBACK


def invite_link(status: dict, vk_app_id: int | None) -> str:
    """VK-ссылка приглашения, иначе — ссылка из ответа бэкенда."""
    return vk_invite_link(vk_app_id, status.get("invite_code", "")) or (
        status.get("invite_link") or ""
    ).strip()


def format_group_card(
    status: dict,
    members: list[dict],
    vk_app_id: int | None = None,
    limit: int = 30,
) -> str:
    role = "владелец" if status.get("is_owner") else "участник"
    can_post = "да" if status.get("can_post") else "нет"
    link = invite_link(status, vk_app_id)

    lines = [
        f"{GROUP_CARD_HEADER}: {group_name(status)}",
        f"Код приглашения: {status.get('invite_code', '')}",
        f"Политика публикации: {posting_policy_text(status.get('posting_policy', ''))}",
        f"Ваша роль: {role}",
        f"Можете публиковать ДЗ: {can_post}",
    ]
    if link:
        lines.append(f"Ссылка-приглашение: {link}")

    total = len(members)
    shown = max(0, min(total, limit))
    lines.append("")
    lines.append(MEMBERS_HEADER_TEMPLATE.format(count=total))
    for number, member in enumerate(members[:shown], start=1):
        lines.append(f"{number}. {member_name(member)} — {member_role(member)}")
    if shown < total:
        lines.append(f"Показаны первые {shown} из {total}")
    return "\n".join(lines)


def format_group_settings(
    members: list[dict],
    posting_policy: str,
    limit: int = MAX_MEMBER_BUTTONS,
) -> str:
    total = len(members)
    shown = max(0, min(total, limit))
    can_add = "да" if posting_policy == POLICY_EVERYONE else "нет"
    lines = [
        "⚙️ Настройки группы",
        "Право публикации участников и политика для новых участников.",
        "",
        f"Политика публикации: {posting_policy_text(posting_policy)}",
        f"Новые участники сразу могут добавлять задания: {can_add}",
        "",
        MEMBERS_HEADER_TEMPLATE.format(count=total),
    ]
    for number, member in enumerate(members[:shown], start=1):
        lines.append(f"{number}. {member_name(member)} — {member_role(member)}")
    if shown < total:
        lines.append(
            f"Показаны первые {shown} из {total}: VK ограничивает число "
            "кнопок управления."
        )
    return "\n".join(lines)


def format_qr_caption(status: dict, vk_app_id: int | None = None) -> str:
    link = invite_link(status, vk_app_id)
    lines = [
        "📱 QR-код приглашения",
        f"Код: {status.get('invite_code', '')}",
    ]
    if link:
        lines.append(link)
    return "\n".join(lines)


def section_stub(title: str) -> str:
    """Заглушка раздела: ядро готово, хэндлеры подключит Шаг 27.4."""
    return (
        f"{title} — раздел появится в следующем обновлении.\n"
        "Пока доступны «👥 Группа» и /help."
    )


__all__ = [
    "CANCELLED_TEXT",
    "GENERIC_ERROR_TEXT",
    "GROUP_NAME_PROMPT",
    "HELP_TEXT",
    "INVITE_CODE_PROMPT",
    "LEFT_GROUP_TEXT",
    "LEAVE_CANCELLED_TEXT",
    "MENU_HINT_TEXT",
    "NOT_IN_GROUP_TEXT",
    "NOT_OWNER_TEXT",
    "ONBOARDING_TEXT",
    "SERVICE_UNAVAILABLE_TEXT",
    "format_group_card",
    "format_group_settings",
    "format_qr_caption",
    "group_name",
    "invite_link",
    "member_name",
    "member_role",
    "posting_policy_text",
    "section_stub",
]
