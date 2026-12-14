"""Plain-text форматтеры VK-бота.

ВК не рендерит HTML/Markdown, поэтому все сообщения — обычный текст. Функции
чистые: принимают ответы бэкенда и возвращают строки, чтобы их можно было
тестировать без сети и Long Poll.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from vk_bot.keyboards import (
    HOMEWORK_PAGE_SIZE,
    MAX_MEMBER_BUTTONS,
    MEMBER_ACTIONS_PAGE_SIZE,
    MEMBERS_PAGE_SIZE,
    OWNER_SELECTION_PAGE_SIZE,
    POLICY_EVERYONE,
    SCHEDULE_PAGE_SIZE,
    format_timezone_label,
    vk_invite_link,
)
from bot_shared.texts import (
    EMPTY_ACTUAL_LIST_TEXT,
    EMPTY_ARCHIVE_LIST_TEXT,
    EMPTY_FILES_TEXT,
    HOMEWORK_CARD_HEADER as HOMEWORK_CARD_HEADER_SHARED,
    HOMEWORK_DELETE_CONFIRM_TEXT,
    HOMEWORK_EDIT_CLARIFICATION_PROMPT_TEXT,
    HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT,
    HOMEWORK_EDIT_NO_CHANGES_TEXT,
    HOMEWORK_EDIT_PREVIEW_HEADER,
    HOMEWORK_EDIT_PROMPT_TEXT,
    HOMEWORK_FILES_DELETE_HINT,
    HOMEWORK_FILES_HEADER,
    HOMEWORK_MANUAL_NO_DESCRIPTION_TEXT,
    HOMEWORK_MANUAL_NO_SUBJECT_TEXT,
    HOMEWORK_MANUAL_PREVIEW_TITLE,
    HOMEWORK_NO_DEADLINE_TEXT,
    HOMEWORK_NO_SUBJECT_TEXT,
    HOMEWORK_OVERDUE_TEXT,
    HOMEWORK_SCOPE_GROUP_TEXT,
    HOMEWORK_SCOPE_PERSONAL_TEXT,
    HOMEWORK_STATUS_DONE_TEXT,
    HOMEWORK_STATUS_PENDING_TEXT,
    INVALID_INVITE_CODE_TEXT,
    LEAVE_OWNER_WARNING_TEXT,
    MENU_HIDDEN_AFTER_LEAVE_TEXT,
    MENU_HINT_TEXT,
    NOT_IN_GROUP_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT,
    ONBOARDING_CREATE_CONFIRM_TEXT,
    ONBOARDING_JOIN_PROMPT_TEXT,
    ONBOARDING_START_TEXT,
    OWNER_ONLY_TEXT,
    SEARCH_EMPTY_RESULTS_TEXT,
    SEARCH_PROMPT_TEXT,
    SERVICE_UNAVAILABLE_TEXT,
    GENERIC_ERROR_TEXT,
    format_attachment_line,
    format_file_size,
    homework_edit_value_lines,
    to_plain_text,
)

GROUP_CARD_HEADER = "👥 Группа"
GROUP_NAME_FALLBACK = "без названия"
MEMBERS_HEADER_TEMPLATE = "Участники ({count}):"
MEMBER_LIST_HEADER = "Участники группы"

ROLE_OWNER = "👑 владелец"
ROLE_CAN_POST = "✏️ ведёт ДЗ группы"
ROLE_MEMBER = "👀 только чтение"

GROUP_SETTINGS_HINT = "Права на групповые ДЗ, передача владения и выход из группы."
LEAVE_CONFIRM_TEXT = (
    "Выйти из группы? Вы больше не будете видеть её задания и расписание."
)
LEAVE_OWNER_WARNING = LEAVE_OWNER_WARNING_TEXT

ONBOARDING_TEXT = ONBOARDING_START_TEXT
HELP_TEXT = (
    "Miracle — трекер домашних заданий.\n\n"
    "Что умею:\n"
    "• /start — начало и меню\n"
    "• 📋 Задания — список, поиск и добавление текстом\n"
    "• 📅 Расписание — сегодня, неделя и импорт\n"
    "• 👥 Группа — приглашение, участники и настройки\n"
    "• /join КОД — войти в группу по коду\n"
    "• /leave — выйти из группы\n"
    "• /cancel или «Отмена» — сбросить текущее действие"
)
INVITE_CODE_PROMPT = ONBOARDING_JOIN_PROMPT_TEXT
CANCELLED_TEXT = "Действие отменено."
NOT_OWNER_TEXT = OWNER_ONLY_TEXT
LEAVE_CANCELLED_TEXT = "Выход отменён."
LEFT_GROUP_TEXT = "Вы вышли из группы."
PERMISSION_GRANTED_TEXT = "Владелец разрешил вам вести ДЗ группы"


def posting_policy_text(policy: str) -> str:
    if policy == POLICY_EVERYONE:
        return "ведут ДЗ все участники"
    return "ДЗ ведёт только владелец"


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


def invite_link(status: dict, vk_group_id: int | None = None) -> str:
    """VK-ссылка приглашения в бота, иначе — ссылка из ответа бэкенда."""
    return (
        (status.get("vk_invite_link") or "").strip()
        or vk_invite_link(vk_group_id, status.get("invite_code", ""))
        or (status.get("invite_link") or "").strip()
    )


def format_group_status(status: dict, vk_group_id: int | None = None) -> str:
    """`/start`: статус группы без отдельного имени и состава (как в TG)."""
    role = "владелец" if status.get("is_owner") else "участник"
    can_post = "да" if status.get("can_post") else "нет"
    link = invite_link(status, vk_group_id)

    lines = [
        "Ваша группа",
        f"Код приглашения: {status.get('invite_code', '')}",
        f"Ваша роль: {role}",
        f"Права на ДЗ: {posting_policy_text(status.get('posting_policy', ''))}",
        f"Можете вести ДЗ группы: {can_post}",
    ]
    if link:
        lines.append(f"Ссылка-приглашение: {link}")
    return "\n".join(lines)


def format_group_card(
    status: dict,
    members: list[dict],
    vk_group_id: int | None = None,
    limit: int | None = None,
) -> str:
    """Карточка группы: название, роль, число участников, политика и инвайт."""
    link = invite_link(status, vk_group_id)
    role = "владелец" if status.get("is_owner") else "участник"

    lines = [
        GROUP_CARD_HEADER,
        f"Название: {group_name(status)}",
        f"Ваша роль: {role}",
        f"Участников: {len(members)}",
        f"Права на ДЗ: {posting_policy_text(status.get('posting_policy', ''))}",
        f"Код приглашения: {status.get('invite_code', '')}",
    ]
    if link:
        lines.append(f"Ссылка-приглашение: {link}")
    return "\n".join(lines)


def format_leave_confirmation(status: dict) -> str:
    """Текст подтверждения выхода; владельцу — предупреждение о владении."""
    lines = [LEAVE_CONFIRM_TEXT]
    if status.get("is_owner"):
        lines.extend(["", LEAVE_OWNER_WARNING])
    return "\n".join(lines)


def format_members_screen(
    members: list[dict],
    page: int = 0,
    limit: int | None = None,
    *,
    is_owner: bool = False,
) -> tuple[str, int, int]:
    """Состав группы; владельцу — по 4 человека на страницу под кнопки.

    Участнику экран остаётся информационным: роли подписаны честно
    («ведёт ДЗ группы» / «только чтение»), без управления.
    """
    total = len(members)
    page_size = MEMBER_ACTIONS_PAGE_SIZE if is_owner else MEMBERS_PAGE_SIZE
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(int(page), pages - 1))
    start = page * page_size
    values = members[start : start + page_size]

    lines: list[str] = [MEMBER_LIST_HEADER]
    if not members:
        lines.append("В группе пока только вы.")
    elif is_owner and pages > 1:
        lines.append(
            f"Участники ({start + 1}–{min(start + page_size, total)} из {total}):"
        )
    for number, member in enumerate(values, start=start + 1):
        lines.append(f"{number}. {member_name(member)} — {member_role(member)}")
    if is_owner:
        lines.extend(
            [
                "",
                "✅/🚫 — выдать или забрать право вести ДЗ группы, "
                "🗑 — удалить участника.",
            ]
        )
    if pages > 1 and not is_owner:
        lines.extend(["", f"Страница {page + 1} из {pages}"])
    return "\n".join(lines), page, pages


def format_group_settings(
    members: list[dict],
    posting_policy: str,
    page: int = 0,
    limit: int | None = None,
) -> tuple[str, int, int]:
    """Настройки группы: массовые права, передача владения и выход.

    Права каждого участника и кик — на экране «Участники», чтобы здесь не
    дублировать столько же кнопок. Возвращает page/pages для совместимости:
    экран больше не листается.
    """
    total = len(members)
    can_post_count = sum(
        1
        for member in members
        if member.get("is_owner") or member.get("can_post")
    )
    new_members = (
        "✏️ ведут ДЗ группы"
        if posting_policy == POLICY_EVERYONE
        else "👀 только чтение"
    )
    lines = [
        "⚙️ Настройки группы",
        GROUP_SETTINGS_HINT,
        "",
        f"Ведут ДЗ группы: {can_post_count} из {total}",
        f"Новые участники: {new_members}",
        "",
        "Передача владения доступна только владельцу; после неё он станет "
        "обычным участником.",
    ]
    return "\n".join(lines), 0, 1


def format_owner_selection(
    members: list[dict], page: int = 0
) -> tuple[str, int, int]:
    """Текст выбора нового владельца; кнопки собирает keyboards."""
    candidates = [member for member in members if not member.get("is_owner")]
    page_size = OWNER_SELECTION_PAGE_SIZE
    pages = max(1, (len(candidates) + page_size - 1) // page_size)
    page = max(0, min(int(page), pages - 1))
    start = page * page_size
    values = candidates[start : start + page_size]

    lines = [
        "👑 Передача владения",
        "Выберите участника — он станет владельцем группы, а вы обычным "
        "участником.",
    ]
    if not candidates:
        lines.append("В группе нет других участников.")
    for member in values:
        lines.append(f"• {member_name(member)} — {member_role(member)}")
    if pages > 1:
        lines.append(f"Страница {page + 1} из {pages}")
    return "\n".join(lines), page, pages


def format_owner_confirmation(member: dict) -> str:
    """Подтверждение передачи владения выбранному участнику."""
    return (
        f"Передать владение группой участнику {member_name(member)}?\n\n"
        "Вы станете обычным участником и потеряете управление группой."
    )


def format_qr_caption(status: dict, vk_group_id: int | None = None) -> str:
    link = invite_link(status, vk_group_id)
    lines = [
        "📱 QR-код приглашения",
        f"Код: {status.get('invite_code', '')}",
    ]
    if link:
        lines.append(link)
    return "\n".join(lines)


# --- Шаг 27.4: задания, расписание и уведомления ---

NO_SUBJECT_TEXT = HOMEWORK_NO_SUBJECT_TEXT
HOMEWORK_EMPTY_TEXT = "Заданий пока нет."
HOMEWORK_EMPTY_ACTUAL_TEXT = EMPTY_ACTUAL_LIST_TEXT
HOMEWORK_EMPTY_ARCHIVE_TEXT = EMPTY_ARCHIVE_LIST_TEXT
HOMEWORK_OVERDUE_MARK = " ⚠️ (просрочено)"
HOMEWORK_OVERDUE_URGENT_MARK = " 🔴 просрочено"
HOMEWORK_ATTACHMENT_MARK_TEMPLATE = " 📎{count}"
HOMEWORK_PERSONAL_MARK = "🔒 Личное"
HOMEWORK_DESCRIPTION_TEXT_LIMIT = 100
HOMEWORK_DESCRIPTION_BUTTON_LIMIT = 30
HOMEWORK_SORT_DEADLINE = "deadline"
HOMEWORK_SORT_SUBJECT = "subject"
HOMEWORK_SORT_TO_SUBJECT_TEXT = "📚 По предметам"
HOMEWORK_SORT_TO_DEADLINE_TEXT = "🔥 По срочности"
MAX_HOMEWORK_ATTACHMENTS = 5
HOMEWORK_CARD_HEADER = HOMEWORK_CARD_HEADER_SHARED
HOMEWORK_DELETE_CONFIRM_HEADER = HOMEWORK_DELETE_CONFIRM_TEXT
HOMEWORK_DELETE_CONFIRM_HINT = ""
HOMEWORK_EDIT_MENU_HEADER = "✏️ Изменить задание"
HOMEWORK_EDIT_SCOPE_GROUP = "👥 Групповое"
HOMEWORK_EDIT_SCOPE_PERSONAL = "🔒 Личное"
HOMEWORK_ATTACHMENTS_EMPTY_TEXT = EMPTY_FILES_TEXT
HOMEWORK_ATTACHMENTS_HEADER = HOMEWORK_FILES_HEADER

# Черновик ДЗ свободным текстом (Шаг 28.2): те же подписи, что в TG, но без
# HTML — сравнение экранов идёт по тексту, поэтому формулировки совпадают.
DRAFT_HEADER = "Понял так:"
DRAFT_NO_SUBJECT = "предмет не определён"
DRAFT_NO_DEADLINE = "не указан"
DRAFT_DUPLICATE_PREFIX = "Похоже, это уже было:"
DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX = " (по расписанию)"
DRAFT_ATTACHMENTS_PREFIX = "Вложения:"
DRAFT_DESCRIPTION_LIMIT = 100
SCOPE_GROUP_LABEL = "👥 Для группы"
SCOPE_PERSONAL_LABEL = "👤 Только для себя"
SCOPE_PERSONAL_ONLY_HINT = "👤 Личное задание (видно только вам)"

SCHEDULE_HEADER = "📅 Расписание"
SCHEDULE_DAY_EMPTY_TEXT = "Пар нет."
SCHEDULE_WEEK_EMPTY_TEXT = "На эту неделю пар нет."
SCHEDULE_IMPORT_HEADER = "🤖 Распознанное расписание"
SCHEDULE_IMPORT_EMPTY_TEXT = "Ничего не распознано. Пришлите другой файл."

NOTIFICATION_SETTINGS_HEADER = "🔔 Настройки уведомлений"
NOTIFICATION_DIGEST_HEADER = "🔔 Напоминание о заданиях"
NOTIFICATION_DIGEST_EMPTY_TEXT = "Актуальных заданий нет."
NOTIFICATION_OVERDUE_HEADER = "🔴 Просрочено:"
NOTIFICATION_BUCKET_LABELS = {
    0: "🔥 На сегодня",
    1: "📅 На завтра",
    2: "📆 Через 2 дня",
    3: "📆 Через 3 дня",
    7: "🗓 Через неделю",
}
NOTIFICATION_DAYS_EMPTY = "Не выбраны"

WEEKDAY_FULL_NAMES = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)
WEEKDAY_TITLES = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)
WEEK_TYPE_LABELS = {"odd": "нечётная", "even": "чётная"}

DEADLINE_INPUT_FORMATS = ("%d.%m.%Y", "%d.%m", "%Y-%m-%d")


def _deadline_as_date(value: object) -> date | None:
    """Привести ISO-строку/date/datetime к date, мусор — None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def format_deadline(value: object, *, with_year: bool = False) -> str | None:
    """Срок в виде «дд.мм» или «дд.мм.гггг»; None — срока нет."""
    parsed = _deadline_as_date(value)
    if parsed is None:
        return None
    if with_year:
        return f"{parsed.day:02d}.{parsed.month:02d}.{parsed.year}"
    return f"{parsed.day:02d}.{parsed.month:02d}"


def parse_deadline_input(text: str, today: date | None = None) -> date | None:
    """Разобрать введённую дату; непонятное — None.

    Поддерживаются «15.12.2026», «15.12» и «2026-12-15». Без года берём
    текущий, а прошедшую дату переносим на следующий год.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    reference = today or date.today()
    for fmt in DEADLINE_INPUT_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if fmt == "%d.%m":
            candidate = parsed.date().replace(year=reference.year)
            if candidate < reference:
                candidate = candidate.replace(year=reference.year + 1)
            return candidate
        return parsed.date()
    return None


def _short_text(text: object, limit: int) -> str:
    """Одна строка без переносов, обрезанная по границе слова (по возможности)."""
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def is_homework_completed(item: dict, user_id: int) -> bool:
    """Выполнено ли задание пользователем: новый флаг или legacy-список."""
    completed = item.get("completed")
    if isinstance(completed, bool):
        return completed
    return user_id in (item.get("completed_by") or [])


def subject_label(item: dict) -> str:
    return (item.get("subject") or "").strip() or NO_SUBJECT_TEXT


def _deadline_suffix(item: dict) -> str:
    deadline = format_deadline(item.get("deadline"))
    return "" if deadline is None else f" до {deadline}"


def _homework_item_line(
    item: dict,
    number: int,
    user_id: int,
    *,
    today: date,
    urgent: bool,
) -> str:
    """Строка задания как в TG: срочность — с предметом, иначе по предметам."""
    description = _truncate_plain(item.get("description"), HOMEWORK_DESCRIPTION_TEXT_LIMIT)
    subject = (item.get("subject") or "").strip()
    if urgent and subject:
        line = f"{number}. {subject} — {description}"
    else:
        line = f"{number}. {description}"

    deadline = _deadline_as_date(item.get("deadline"))
    if deadline is not None:
        line += f" до {format_deadline(deadline)}"
    completed = is_homework_completed(item, user_id)
    if completed:
        line += " ✅"
    elif deadline is not None and deadline < today:
        line += HOMEWORK_OVERDUE_URGENT_MARK if urgent else HOMEWORK_OVERDUE_MARK
    attachments_count = len(item.get("attachments") or [])
    if attachments_count:
        line += HOMEWORK_ATTACHMENT_MARK_TEMPLATE.format(count=attachments_count)
    if item.get("is_personal"):
        line += f" {HOMEWORK_PERSONAL_MARK}"
    return line


def _group_by_subject(items: list[dict]) -> list[tuple[str | None, list[dict]]]:
    """Сгруппировать задания по предмету в порядке появления; None — последним."""
    groups: dict[str | None, list[dict]] = {}
    order: list[str | None] = []
    for item in items:
        subject = (item.get("subject") or "").strip() or None
        if subject not in groups:
            groups[subject] = []
            order.append(subject)
        groups[subject].append(item)
    order = [subject for subject in order if subject is not None]
    if None in groups:
        order.append(None)
    return [(subject, groups[subject]) for subject in order]


def format_homework_list(
    items: list[dict],
    user_id: int,
    *,
    page: int = 0,
    include_archived: bool = False,
    sort_by: str = HOMEWORK_SORT_DEADLINE,
    today: date | None = None,
) -> str:
    """Текст страницы списка заданий; клавиатура собирается отдельно.

    Текст повторяет TG-список байт-в-байт (без HTML): по срочности — плоский
    список с предметом в строке, по предметам — группы. VK листает список
    страницами, поэтому внизу добавляется только подпись страницы.
    """
    today = today or date.today()
    if sort_by not in (HOMEWORK_SORT_SUBJECT, HOMEWORK_SORT_DEADLINE):
        sort_by = HOMEWORK_SORT_DEADLINE
    total = len(items)
    if not items:
        return HOMEWORK_EMPTY_ARCHIVE_TEXT if include_archived else HOMEWORK_EMPTY_ACTUAL_TEXT

    pages = max(1, (total + HOMEWORK_PAGE_SIZE - 1) // HOMEWORK_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * HOMEWORK_PAGE_SIZE
    visible = items[start : start + HOMEWORK_PAGE_SIZE]

    lines: list[str] = []
    number = start
    if sort_by == HOMEWORK_SORT_DEADLINE:
        for item in visible:
            number += 1
            lines.append(
                _homework_item_line(item, number, user_id, today=today, urgent=True)
            )
    else:
        for subject, group_items in _group_by_subject(visible):
            lines.append(subject if subject is not None else NO_SUBJECT_TEXT)
            for item in group_items:
                number += 1
                lines.append(
                    _homework_item_line(
                        item, number, user_id, today=today, urgent=False
                    )
                )

    if pages > 1:
        lines.append("")
        lines.append(f"Страница {page + 1} из {pages}")
    return "\n".join(lines)


def _attachment_line(number: int, attachment: dict) -> str:
    """Строка вложения — общий формат с TG."""
    return format_attachment_line(number, attachment)


def _format_size(size: object) -> str | None:
    """Размер файла — общий формат с TG."""
    return format_file_size(size)


def format_homework_card(
    item: dict, user_id: int, *, today: date | None = None
) -> str:
    """Карточка одного задания со всеми полями и вложениями."""
    today = today or date.today()
    completed = is_homework_completed(item, user_id)
    deadline = _deadline_as_date(item.get("deadline"))
    deadline_text = format_deadline(deadline, with_year=True) or HOMEWORK_NO_DEADLINE_TEXT
    if item.get("deadline_from_schedule") and deadline is not None:
        deadline_text += " (по расписанию)"
    if deadline is not None and not completed and deadline < today:
        deadline_text += HOMEWORK_OVERDUE_TEXT

    lines = [
        HOMEWORK_CARD_HEADER,
        f"Предмет: {subject_label(item)}",
        f"Описание: {item.get('description') or ''}",
        f"Срок: {deadline_text}",
        (
            f"Область: "
            f"{HOMEWORK_SCOPE_PERSONAL_TEXT if item.get('is_personal') else HOMEWORK_SCOPE_GROUP_TEXT}"
        ),
        (
            f"Статус: "
            f"{HOMEWORK_STATUS_DONE_TEXT if completed else HOMEWORK_STATUS_PENDING_TEXT}"
        ),
        f"Вложения: {len(item.get('attachments') or [])}/{MAX_HOMEWORK_ATTACHMENTS}",
    ]
    attachments = item.get("attachments") or []
    if attachments:
        lines.append("")
        lines.append(f"Вложения ({len(attachments)}):")
        for number, attachment in enumerate(attachments, start=1):
            lines.append(_attachment_line(number, attachment))
    return "\n".join(lines)


def format_homework_edit_menu(item: dict, user_id: int) -> str:
    """Экран правки как в TG: текущие поля и область задания."""
    subject = (item.get("subject") or "").strip()
    description = item.get("description") or ""
    deadline = format_deadline(item.get("deadline"))
    if deadline is not None and item.get("deadline_from_schedule"):
        deadline_text = deadline + DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX
    elif deadline is not None:
        deadline_text = deadline
    else:
        deadline_text = DRAFT_NO_DEADLINE

    lines = [
        HOMEWORK_EDIT_MENU_HEADER,
        (
            HOMEWORK_EDIT_SCOPE_PERSONAL
            if item.get("is_personal")
            else HOMEWORK_EDIT_SCOPE_GROUP
        ),
        f"Предмет: {subject or DRAFT_NO_SUBJECT}",
        f"Задание: {_truncate_plain(description, HOMEWORK_DESCRIPTION_TEXT_LIMIT)}",
        f"Срок: {deadline_text}",
        (
            f"Вложения: {len(item.get('attachments') or [])}/"
            f"{MAX_HOMEWORK_ATTACHMENTS}"
        ),
    ]
    return "\n".join(lines)


def format_homework_deadline_menu(item: dict) -> str:
    deadline = format_deadline(item.get("deadline"))
    if deadline is None:
        current = DRAFT_NO_DEADLINE
    elif item.get("deadline_from_schedule"):
        current = f"{deadline} (по расписанию)"
    else:
        current = deadline
    return f"📅 Срок задания\nСейчас: {current}"


def format_homework_attachments_screen(item: dict) -> str:
    attachments = item.get("attachments") or []
    lines = [
        HOMEWORK_ATTACHMENTS_HEADER,
        f"Файлов: {len(attachments)}/{MAX_HOMEWORK_ATTACHMENTS}",
    ]
    if not attachments:
        lines.append(HOMEWORK_ATTACHMENTS_EMPTY_TEXT)
    else:
        for number, attachment in enumerate(attachments, start=1):
            lines.append(_attachment_line(number, attachment))
        if item.get("can_edit"):
            lines.append("")
            lines.append(HOMEWORK_FILES_DELETE_HINT)
    return "\n".join(lines)


def format_homework_delete_confirm(item: dict) -> str:
    """Подтверждение удаления слово в слово как в TG."""
    description = item.get("description") or ""
    return "\n".join(
        [
            HOMEWORK_DELETE_CONFIRM_HEADER,
            f"«{_truncate_plain(description, HOMEWORK_DESCRIPTION_TEXT_LIMIT)}»",
        ]
    )


# --- LLM-правка существующего ДЗ (Шаг 29.6b) ---


def format_homework_edit_prompt() -> str:
    """Приглашение написать свободную правку задания."""
    return HOMEWORK_EDIT_PROMPT_TEXT


def format_homework_edit_clarification(draft: dict) -> str:
    """Один уточняющий вопрос; ответ пользователь присылает текстом."""
    question = draft.get("clarification_question") or "Что именно изменить?"
    return f"❓ {question}\n\n{HOMEWORK_EDIT_CLARIFICATION_PROMPT_TEXT}"


def format_homework_edit_preview(draft: dict) -> str:
    """Preview «было → станет» только для изменённых полей."""
    lines = [HOMEWORK_EDIT_PREVIEW_HEADER]
    if draft.get("has_changes"):
        lines.extend(
            homework_edit_value_lines(
                list(draft.get("fields") or []),
                format_deadline=format_deadline,
            )
        )
    else:
        lines.append(HOMEWORK_EDIT_NO_CHANGES_TEXT)
    return "\n".join(lines)


def format_homework_edit_manual_fallback(item: dict) -> str:
    """Ручной fallback правки: без потери текущих значений задания."""
    return HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT


def _truncate_plain(text: object, limit: int) -> str:
    """Обрезка как в TG (`_truncate`): без схлопывания переносов строк."""
    value = str(text or "")
    if len(value) <= limit:
        return value
    return value[:limit] + "…"


def format_homework_draft(
    draft: dict,
    attachments_count: int = 0,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> str:
    """Предпросмотр черновика ДЗ свободным текстом (Шаг 28.2).

    Тот же экран, что `bot.formatting.format_homework_draft`, но обычным
    текстом: VK не принимает HTML. Поля приходят от LLM, поэтому
    экранировать нечего — разметки здесь нет.
    """
    subject = draft.get("subject")
    description = draft.get("description") or ""
    deadline = format_deadline(draft.get("deadline"))
    if deadline is not None and draft.get("deadline_from_schedule"):
        deadline_text = deadline + DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX
    elif deadline is not None:
        deadline_text = deadline
    else:
        deadline_text = DRAFT_NO_DEADLINE

    subject_text = subject or DRAFT_NO_SUBJECT
    if scope == "personal":
        scope_text = (
            SCOPE_PERSONAL_LABEL if can_toggle_scope else SCOPE_PERSONAL_ONLY_HINT
        )
    else:
        scope_text = SCOPE_GROUP_LABEL

    lines = [
        DRAFT_HEADER,
        scope_text,
        f"Предмет: {subject_text}",
        f"Задание: {_truncate_plain(description, DRAFT_DESCRIPTION_LIMIT)}",
        f"Срок: {deadline_text}",
    ]

    if attachments_count > 0:
        lines.append(f"{DRAFT_ATTACHMENTS_PREFIX} {attachments_count} шт.")

    if draft.get("needs_clarification"):
        question = draft.get("clarification_question") or DRAFT_NO_SUBJECT
        lines.append(f"❓ {question}")

    if draft.get("is_duplicate"):
        existing = draft.get("duplicate_description") or description
        lines.append(
            f"{DRAFT_DUPLICATE_PREFIX} "
            f"{_truncate_plain(existing, DRAFT_DESCRIPTION_LIMIT)}"
        )

    return "\n".join(lines)


def format_homework_manual_draft(
    draft: dict,
    attachments_count: int = 0,
    scope: str = "group",
    can_toggle_scope: bool = False,
) -> str:
    """Предпросмотр ручного черновика без LLM: тот же экран, что в TG."""
    subject = draft.get("subject")
    description = (draft.get("description") or "").strip()
    deadline = format_deadline(draft.get("deadline"))
    deadline_text = deadline if deadline is not None else DRAFT_NO_DEADLINE

    subject_text = subject or HOMEWORK_MANUAL_NO_SUBJECT_TEXT
    description_text = (
        _truncate_plain(description, DRAFT_DESCRIPTION_LIMIT)
        if description
        else HOMEWORK_MANUAL_NO_DESCRIPTION_TEXT
    )
    if scope == "personal":
        scope_text = (
            SCOPE_PERSONAL_LABEL if can_toggle_scope else SCOPE_PERSONAL_ONLY_HINT
        )
    else:
        scope_text = SCOPE_GROUP_LABEL

    lines = [
        HOMEWORK_MANUAL_PREVIEW_TITLE,
        scope_text,
        f"Предмет: {subject_text}",
        f"Задание: {description_text}",
        f"Срок: {deadline_text}",
    ]
    if attachments_count > 0:
        lines.append(f"{DRAFT_ATTACHMENTS_PREFIX} {attachments_count} шт.")
    return "\n".join(lines)


def format_saved_draft(result: dict) -> str:
    """Итог подтверждения черновика — слово в слово как в TG."""
    subject = result.get("subject")
    description = result.get("description") or ""
    described = f"[{subject}] {description}".strip() if subject else description
    deadline = format_deadline(result.get("deadline"))
    suffix = "Срок не указан" if deadline is None else f"Срок: {deadline}"
    if result.get("is_duplicate"):
        return f"Это задание уже есть: {described}. {suffix}"
    return f"Записал: {described}. {suffix}"


def format_search_prompt() -> str:
    return SEARCH_PROMPT_TEXT


def format_search_results(
    items: list[dict], user_id: int, query: str, *, page: int = 0
) -> str:
    """Результаты поиска: заголовок TG + тот же список заданий."""
    if not items:
        return SEARCH_EMPTY_RESULTS_TEXT
    body = format_homework_list(
        items,
        user_id,
        page=page,
        include_archived=False,
        sort_by=HOMEWORK_SORT_SUBJECT,
    )
    return f"🔍 Найдено по запросу «{query}»:\n\n{body}"


# --- Расписание ---


def _entry_sort_key(entry: dict) -> tuple:
    number = entry.get("lesson_number")
    if not isinstance(number, int) or isinstance(number, bool):
        number = 99
    return (int(entry.get("weekday") or 0), number, str(entry.get("subject") or ""))


def _lesson_line(number: int, entry: dict) -> str:
    subject = (entry.get("subject") or "").strip() or NO_SUBJECT_TEXT
    parts = [f"{number}. {subject}"]
    details: list[str] = []
    if entry.get("lesson_time"):
        details.append(str(entry["lesson_time"]))
    if entry.get("room"):
        details.append(f"каб. {entry['room']}")
    if entry.get("teacher"):
        details.append(str(entry["teacher"]))
    week_type = WEEK_TYPE_LABELS.get(str(entry.get("week_type") or ""))
    if week_type:
        details.append(week_type)
    if details:
        parts.append(" — " + " · ".join(details))
    return "".join(parts)


def _scope_word(scope: str) -> str:
    return {
        "group": "общее",
        "personal": "личное",
        "effective": "действующее",
    }.get(scope, scope)


SCHEDULE_MODE_BIWEEKLY = "biweekly"


def _parity_for_date(
    target_date: date, today: date, current_week_parity: str | None
) -> str | None:
    """Чётность недели целевой даты относительно идущей недели."""
    if current_week_parity not in ("odd", "even"):
        return None
    target_monday = target_date - timedelta(days=target_date.weekday())
    today_monday = today - timedelta(days=today.weekday())
    weeks = (target_monday - today_monday).days // 7
    if weeks % 2 == 0:
        return current_week_parity
    return "even" if current_week_parity == "odd" else "odd"


def _entry_applies(
    entry: dict,
    target_date: date,
    day_parity: str | None,
    schedule_mode: str,
) -> bool:
    """Показывать ли слот в этот день: совпадает день и тип недели."""
    if int(entry.get("weekday") or 0) != target_date.weekday():
        return False
    week_type = entry.get("week_type") or "every"
    if schedule_mode != SCHEDULE_MODE_BIWEEKLY:
        return week_type == "every"
    return week_type == "every" or week_type == day_parity


def format_schedule_day(
    entries: list[dict],
    target_date: date,
    *,
    scope: str = "effective",
    page: int = 0,
    schedule_mode: str = "weekly",
    current_week_parity: str | None = None,
    today: date | None = None,
) -> tuple[str, int]:
    """Один день: текст и число страниц (длинный день листается)."""
    today = today or date.today()
    parity = _parity_for_date(target_date, today, current_week_parity)
    day_entries = sorted(
        (
            entry
            for entry in entries
            if _entry_applies(entry, target_date, parity, schedule_mode)
        ),
        key=_entry_sort_key,
    )
    pages = max(1, (len(day_entries) + SCHEDULE_PAGE_SIZE - 1) // SCHEDULE_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    visible = day_entries[
        page * SCHEDULE_PAGE_SIZE : (page + 1) * SCHEDULE_PAGE_SIZE
    ]

    lines = [
        f"{SCHEDULE_HEADER} на {target_date.day:02d}.{target_date.month:02d}"
        f" ({WEEKDAY_FULL_NAMES[target_date.weekday()]})",
        f"Показываю: {_scope_word(scope)}",
        "",
    ]
    if not visible:
        lines.append(SCHEDULE_DAY_EMPTY_TEXT)
    else:
        for number, entry in enumerate(visible, start=1):
            lines.append(_lesson_line(number, entry))
    if pages > 1:
        lines.append("")
        lines.append(f"Страница {page + 1} из {pages}")
    return "\n".join(lines), pages


def format_schedule_week(
    entries: list[dict],
    week_start: date,
    *,
    scope: str = "effective",
    page: int = 0,
    schedule_mode: str = "weekly",
    current_week_parity: str | None = None,
    today: date | None = None,
) -> tuple[str, int]:
    """Неделя: пары сгруппированы по дням, список листается страницами."""
    today = today or date.today()
    ordered = sorted(
        (
            entry
            for entry in entries
            if 0 <= int(entry.get("weekday") or 0) <= 6
            and _entry_applies(
                entry,
                week_start + timedelta(days=int(entry.get("weekday") or 0)),
                _parity_for_date(
                    week_start + timedelta(days=int(entry.get("weekday") or 0)),
                    today,
                    current_week_parity,
                ),
                schedule_mode,
            )
        ),
        key=_entry_sort_key,
    )
    pages = max(1, (len(ordered) + SCHEDULE_PAGE_SIZE - 1) // SCHEDULE_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    visible = ordered[page * SCHEDULE_PAGE_SIZE : (page + 1) * SCHEDULE_PAGE_SIZE]

    week_end = week_start + timedelta(days=6)
    lines = [
        f"{SCHEDULE_HEADER} на неделю "
        f"{week_start.day:02d}.{week_start.month:02d} – "
        f"{week_end.day:02d}.{week_end.month:02d}",
        f"Показываю: {_scope_word(scope)}",
    ]
    if not visible:
        lines.append("")
        lines.append(SCHEDULE_WEEK_EMPTY_TEXT)
    else:
        current_weekday: int | None = None
        for entry in visible:
            weekday = int(entry.get("weekday") or 0)
            if weekday != current_weekday:
                current_weekday = weekday
                day_date = week_start + timedelta(days=weekday)
                lines.append("")
                lines.append(
                    f"{WEEKDAY_TITLES[weekday]} "
                    f"({day_date.day:02d}.{day_date.month:02d})"
                )
            number = entry.get("lesson_number")
            lines.append(
                _lesson_line(
                    number if isinstance(number, int) and number > 0 else 1,
                    entry,
                )
            )
    if pages > 1:
        lines.append("")
        lines.append(f"Страница {page + 1} из {pages}")
    return "\n".join(lines), pages


def format_schedule_empty(scope: str = "effective") -> str:
    return (
        f"{SCHEDULE_HEADER}\n"
        f"Показываю: {_scope_word(scope)}\n\n"
        "Расписание пустое. Владелец может загрузить его через «🤖 Импорт "
        "из файлов», участник — вести своё личное."
    )


def format_schedule_import_prompt(scope: str, count: int, has_text: bool) -> str:
    lines = [
        f"🤖 Импорт расписания ({_scope_word(scope)})",
        "Пришлите фото или файлы расписания (до 10). Можно добавить "
        "несколько сообщений.",
        "",
        f"Файлов: {count}",
    ]
    if has_text:
        lines.append("Текст: добавлен")
    return "\n".join(lines)


def format_schedule_draft(draft: dict, scope: str) -> str:
    slots = list(draft.get("slots") or [])
    new_subjects = list(draft.get("new_subjects") or [])
    lines = [
        f"{SCHEDULE_IMPORT_HEADER} ({_scope_word(scope)})",
        f"Распознано пар: {len(slots)}",
    ]
    if not slots:
        lines.append("")
        lines.append(SCHEDULE_IMPORT_EMPTY_TEXT)
        return "\n".join(lines)

    current_weekday: int | None = None
    for slot in sorted(slots, key=_entry_sort_key):
        weekday = int(slot.get("weekday") or 0)
        if weekday != current_weekday:
            current_weekday = weekday
            lines.append("")
            lines.append(WEEKDAY_TITLES[weekday] if 0 <= weekday <= 6 else "День")
        subject = (slot.get("subject") or "").strip() or NO_SUBJECT_TEXT
        week_type = WEEK_TYPE_LABELS.get(str(slot.get("week_type") or ""))
        suffix = f" ({week_type})" if week_type else ""
        lines.append(f"• {subject}{suffix}")
    if new_subjects:
        lines.append("")
        lines.append("Новые предметы: " + ", ".join(map(str, new_subjects)))
    lines.append("")
    lines.append("Сохранить: «Дополнить» или «Заменить».")
    return "\n".join(lines)


# --- Уведомления ---


def _notification_lead_days_text(days: int) -> str:
    """Окно ежедневных напоминаний: «в день сдачи», «за 7 дней»."""
    if days == 0:
        return "в день сдачи"
    if days % 10 == 1 and days % 100 != 11:
        word = "день"
    elif 2 <= days % 10 <= 4 and not 12 <= days % 100 <= 14:
        word = "дня"
    else:
        word = "дней"
    return f"за {days} {word} до сдачи"


def format_notification_settings(settings: dict) -> str:
    enabled = bool(settings.get("enabled"))
    overdue = bool(settings.get("include_overdue"))
    offset = settings.get("timezone_offset_minutes")
    if not isinstance(offset, int):
        offset = 0
    tz_mode = "вручную" if settings.get("timezone_is_manual") else "авто"
    notify_time = settings.get("notify_time") or "19:00"
    lead_days = settings.get("lead_days")
    if not isinstance(lead_days, int):
        lead_days = 1

    lines = [
        NOTIFICATION_SETTINGS_HEADER,
        f"Статус: {'✅ Включены' if enabled else '🔕 Выключены'}",
        f"Время отправки: ⏰ {notify_time}",
        (
            "Напоминания: каждый день "
            f"{_notification_lead_days_text(lead_days)}"
        ),
        f"Просроченные: {'✅ Включены' if overdue else '❌ Скрыты'}",
        f"Часовой пояс: {format_timezone_label(offset)} ({tz_mode})",
    ]
    return "\n".join(lines)


def _notification_item_line(item: dict, *, with_deadline: bool = False) -> str:
    subject = (item.get("subject") or "").strip()
    description = _short_text(item.get("description"), 100)
    line = f"• {subject + ': ' if subject else ''}{description}"
    if with_deadline:
        deadline = format_deadline(item.get("deadline"))
        if deadline:
            line += f" (до {deadline})"
    if item.get("is_personal"):
        line += " 👤"
    return line


def format_notification_digest(due: dict) -> str:
    """Plain-text сводка для VK (без HTML, как и все сообщения бота)."""
    lines = [NOTIFICATION_DIGEST_HEADER]
    overdue = list(due.get("overdue") or [])
    upcoming = list(due.get("upcoming") or [])
    if not overdue and not upcoming:
        lines.append("")
        lines.append(NOTIFICATION_DIGEST_EMPTY_TEXT)
        return "\n".join(lines)

    if overdue:
        lines.append("")
        lines.append(NOTIFICATION_OVERDUE_HEADER)
        for item in overdue:
            lines.append(_notification_item_line(item, with_deadline=True))
    for bucket in upcoming:
        days_before = bucket.get("days_before")
        label = NOTIFICATION_BUCKET_LABELS.get(
            days_before, f"Через {days_before} дн."
        )
        target = format_deadline(bucket.get("target_date"), with_year=True)
        header = f"{label} ({target}):" if target else f"{label}:"
        lines.append("")
        lines.append(header)
        for item in bucket.get("items") or []:
            lines.append(_notification_item_line(item))
    return "\n".join(lines)


def split_text(text: str, limit: int = 4000) -> list[str]:
    """Разбить длинный текст по строкам, не разрывая слова без нужды.

    VK принимает сообщение до ~4096 символов; лимит 4000 оставляет запас.
    """
    value = str(text or "")
    if len(value) <= limit:
        return [value]
    parts: list[str] = []
    current = ""
    for line in value.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                parts.append(current.rstrip("\n"))
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            parts.append(current.rstrip("\n"))
            current = line
        else:
            current += line
    if current:
        parts.append(current.rstrip("\n"))
    return parts or [""]


__all__ = [
    "CANCELLED_TEXT",
    "GENERIC_ERROR_TEXT",
    "HELP_TEXT",
    "INVITE_CODE_PROMPT",
    "LEFT_GROUP_TEXT",
    "LEAVE_CANCELLED_TEXT",
    "MENU_HINT_TEXT",
    "NOT_IN_GROUP_TEXT",
    "NOT_OWNER_TEXT",
    "ONBOARDING_TEXT",
    "SERVICE_UNAVAILABLE_TEXT",
    "NO_SUBJECT_TEXT",
    "format_deadline",
    "format_group_card",
    "format_group_settings",
    "format_homework_attachments_screen",
    "format_homework_card",
    "format_homework_deadline_menu",
    "format_homework_delete_confirm",
    "format_homework_edit_menu",
    "format_homework_list",
    "format_notification_digest",
    "format_notification_settings",
    "format_qr_caption",
    "format_schedule_day",
    "format_schedule_draft",
    "format_schedule_empty",
    "format_schedule_import_prompt",
    "format_schedule_week",
    "format_search_prompt",
    "format_search_results",
    "group_name",
    "invite_link",
    "is_homework_completed",
    "member_name",
    "member_role",
    "parse_deadline_input",
    "to_plain_text",
    "posting_policy_text",
    "split_text",
    "subject_label",
]
