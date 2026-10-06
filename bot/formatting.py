"""Чистое форматирование списка ДЗ для Telegram.

Никаких обращений к бэкенду и Telegram: функции принимают уже полученные
данные и возвращают готовый HTML-текст и клавиатуру. Вынесено отдельно,
чтобы покрывать тестами без запуска aiogram-диспетчера.

Формат ответа бэкенда (`HomeworkOut`): id, subject, description, deadline,
needs_clarification, clarification_question, created_at, completed_by,
is_duplicate.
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
            button_label = _escape(_truncate(raw_description, DESCRIPTION_BUTTON_LIMIT))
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
