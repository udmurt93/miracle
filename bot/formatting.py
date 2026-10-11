"""Чистое форматирование сообщений бота для Telegram.

Никаких обращений к бэкенду и Telegram: функции принимают уже полученные
данные и возвращают готовый HTML-текст и клавиатуру. Вынесено отдельно,
чтобы покрывать тестами без запуска aiogram-диспетчера.

Формат ответа бэкенда (`HomeworkOut`): id, subject, description, deadline,
needs_clarification, clarification_question, created_at, completed_by,
is_duplicate. Для состава группы — `MemberOut`: telegram_user_id, full_name,
is_owner, can_post.
"""

from __future__ import annotations

import html
from datetime import date, datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# Подпись для заданий без определённого предмета (LLM не смогла его найти).
NO_SUBJECT_LABEL = "Без предмета"
EMPTY_LIST_TEXT = "Заданий пока нет."

# Лимит длины сообщения Telegram.
TEXT_LIMIT = 4096
# Описание в тексте обрезаем до 100 символов, в подписи кнопки — до 30.
DESCRIPTION_TEXT_LIMIT = 100
DESCRIPTION_BUTTON_LIMIT = 30
ELLIPSIS = "…"

# Политика публикации: значения совпадают с бэкендом (crud.POSTING_POLICY_*).
POSTING_POLICY_OWNER_ONLY = "owner_only"
POSTING_POLICY_EVERYONE = "everyone"

# Список участников: заголовок и лимит длины имени в подписи кнопки.
MEMBER_LIST_HEADER = "Участники группы"
MEMBER_NAME_BUTTON_LIMIT = 30

# Предпросмотр черновика ДЗ.
DRAFT_HEADER = "Понял так:"
DRAFT_NO_SUBJECT = "предмет не определён"
DRAFT_NO_DEADLINE = "не указан"
DRAFT_DUPLICATE_PREFIX = "Похоже, это уже было:"


def _truncate(text: str, limit: int) -> str:
    """Обрезать строку до `limit` символов, добавив многоточие."""
    if len(text) <= limit:
        return text
    return text[:limit] + ELLIPSIS


def _escape(text: str) -> str:
    """Экранировать HTML во всём, что пришло от LLM или пользователя."""
    return html.escape(text, quote=False)


def format_deadline(value: object) -> str | None:
    """Привести дедлайн к «дд.мм», иначе None.

    Принимает ISO-строку (`"2026-10-15"`), `date` или `datetime`; мусор и
    None дают None, чтобы вызывающий код не падал на неожиданном значении.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        day = value.day
        month = value.month
    elif isinstance(value, date):
        day = value.day
        month = value.month
    elif isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return None
        day = parsed.day
        month = parsed.month
    else:
        return None
    return f"{day:02d}.{month:02d}"


def _group_by_subject(
    items: list[dict],
) -> list[tuple[str | None, list[dict]]]:
    """Сгруппировать задания по предмету в порядке появления.

    Пустой предмет (None или "") уходит в группу «Без предмета» и всегда
    идёт последней.
    """
    groups: dict[str | None, list[dict]] = {}
    order: list[str | None] = []
    for item in items:
        subject = item.get("subject") or None
        if subject not in groups:
            groups[subject] = []
            order.append(subject)
        groups[subject].append(item)
    order = [subject for subject in order if subject is not None]
    if None in groups:
        order.append(None)
    return [(subject, groups[subject]) for subject in order]


def _render(
    items: list[dict],
    telegram_user_id: int,
    shown: int,
    total: int,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Собрать текст и клавиатуру для первых `shown` заданий."""
    lines: list[str] = []
    rows: list[list[InlineKeyboardButton]] = []
    number = 0

    for subject, group_items in _group_by_subject(items[:shown]):
        label = subject if subject is not None else NO_SUBJECT_LABEL
        lines.append(f"<b>{_escape(label)}</b>")
        for item in group_items:
            number += 1
            raw_description = item.get("description") or ""
            # Сначала обрезаем сырой текст, потом экранируем: иначе можно
            # разрезать HTML-сущность (&amp;) пополам.
            line = f"{number}. {_escape(_truncate(raw_description, DESCRIPTION_TEXT_LIMIT))}"
            deadline = format_deadline(item.get("deadline"))
            if deadline is not None:
                line += f" до {deadline}"
            completed = telegram_user_id in (item.get("completed_by") or [])
            if completed:
                line += " ✅"
            lines.append(line)

            marker = "↩️" if completed else "✅"
            # В подписи кнопки HTML не экранируем: Telegram не разбирает
            # разметку в тексте инлайн-кнопок, поэтому «&amp;» показался бы
            # пользователю буквально.
            button_label = _truncate(raw_description, DESCRIPTION_BUTTON_LIMIT)
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"{marker} {number}. {button_label}",
                        callback_data=f"toggle:{item['id']}",
                    )
                ]
            )

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    keyboard = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    return "\n".join(lines), keyboard


def format_homework_list(
    items: list[dict],
    telegram_user_id: int,
    limit: int = 30,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Отформатировать список ДЗ: текст (HTML) и клавиатуру отметок.

    Возвращает `(text, keyboard)`. Для пустого списка — сообщение об
    отсутствии заданий и `None` вместо клавиатуры. Если заданий больше
    `limit`, показываем первые `limit` и подписываем, сколько всего. Если
    даже урезанный текст не влезает в лимит Telegram (4096), показываем
    меньше заданий и обновляем подпись «Показаны первые N из M».
    """
    if not items:
        return EMPTY_LIST_TEXT, None

    total = len(items)
    shown = max(1, min(total, limit))
    while True:
        text, keyboard = _render(items, telegram_user_id, shown, total)
        if len(text) <= TEXT_LIMIT or shown <= 1:
            return text, keyboard
        shown -= 1


def format_homework_draft(draft: dict) -> str:
    """Собрать предпросмотр черновика ДЗ (HTML) для подтверждения.

    `draft` — ответ бэкенда (`HomeworkDraftOut`): subject, description, deadline,
    needs_clarification, clarification_question, is_duplicate,
    duplicate_description. Всё, что пришло от LLM, экранируется: сообщение
    уходит с `parse_mode=HTML`.
    """
    subject = draft.get("subject")
    description = draft.get("description") or ""
    deadline = format_deadline(draft.get("deadline"))

    subject_text = _escape(subject) if subject else DRAFT_NO_SUBJECT
    lines = [
        f"<b>{DRAFT_HEADER}</b>",
        f"Предмет: {subject_text}",
        # Сначала обрезаем сырой текст, потом экранируем — иначе можно разрезать
        # HTML-сущность (&amp;) пополам.
        f"Задание: {_escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))}",
        f"Срок: {deadline if deadline is not None else DRAFT_NO_DEADLINE}",
    ]

    if draft.get("needs_clarification"):
        question = draft.get("clarification_question") or DRAFT_NO_SUBJECT
        lines.append(f"❓ {_escape(question)}")

    if draft.get("is_duplicate"):
        # Показываем описание уже существующего задания, а если бэкенд его не
        # прислал — хотя бы текущее.
        existing = draft.get("duplicate_description") or description
        lines.append(
            f"{DRAFT_DUPLICATE_PREFIX} "
            f"{_escape(_truncate(existing, DESCRIPTION_TEXT_LIMIT))}"
        )

    return "\n".join(lines)


def format_members(
    members: list[dict],
    posting_policy: str,
    limit: int = 30,
) -> tuple[str, InlineKeyboardMarkup]:
    """Собрать список участников группы и клавиатуру управления правами.

    `members` — ответ бэкенда (`MemberOut`): telegram_user_id, full_name,
    is_owner, can_post. Клавиатура непустая всегда: внизу кнопка смены
    политики для новых участников. У владельца кнопки нет — его собственное
    право публикации снять нельзя. Если участников больше `limit`, показываем
    первых `limit` и подписываем, сколько всего.
    """
    total = len(members)
    shown = max(0, min(total, limit))

    lines: list[str] = [f"<b>{MEMBER_LIST_HEADER}</b>"]
    rows: list[list[InlineKeyboardButton]] = []

    for number, member in enumerate(members[:shown], start=1):
        telegram_user_id = member["telegram_user_id"]
        # Имя приходит из Telegram, поэтому экранируем его для HTML.
        raw_name = member.get("full_name") or f"Участник {telegram_user_id}"
        is_owner = bool(member.get("is_owner"))

        line = f"{number}. {_escape(raw_name)}"
        if is_owner:
            lines.append(f"{line} (владелец)")
            continue
        lines.append(line)

        can_post = bool(member.get("can_post"))
        marker = "✅" if can_post else "🚫"
        # В подписи кнопки имя не экранируем: Telegram не разбирает HTML в
        # тексте инлайн-кнопок, и «&amp;» показался бы пользователю буквально.
        button_name = _truncate(raw_name, MEMBER_NAME_BUTTON_LIMIT)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{marker} {button_name}",
                    # callback_data несёт НОВОЕ значение права, а не текущее.
                    callback_data=f"perm:{telegram_user_id}:{0 if can_post else 1}",
                )
            ]
        )

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    if posting_policy == POSTING_POLICY_EVERYONE:
        policy_text = "Новым участникам: запретить"
        policy_value = POSTING_POLICY_OWNER_ONLY
    else:
        policy_text = "Новым участникам: разрешить добавлять"
        policy_value = POSTING_POLICY_EVERYONE

    can_add = "да" if posting_policy == POSTING_POLICY_EVERYONE else "нет"
    lines.append("")
    lines.append(f"Новые участники сразу могут добавлять задания: {can_add}")
    rows.append(
        [
            InlineKeyboardButton(
                text=policy_text,
                callback_data=f"policy:{policy_value}",
            )
        ]
    )

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)
