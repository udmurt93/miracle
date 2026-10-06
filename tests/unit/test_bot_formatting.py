"""Тесты чистого форматирования списка ДЗ (bot/formatting.py)."""

from __future__ import annotations

from datetime import date

from bot.formatting import (
    DESCRIPTION_TEXT_LIMIT,
    TEXT_LIMIT,
    format_deadline,
    format_homework_list,
)


def _item(
    id: int,
    subject: str | None,
    description: str,
    deadline: str | None = None,
    completed_by: list[int] | None = None,
) -> dict:
    return {
        "id": id,
        "subject": subject,
        "description": description,
        "deadline": deadline,
        "completed_by": completed_by or [],
    }


def test_groups_by_subject_with_numbering() -> None:
    items = [
        _item(1, "Математика", "№5"),
        _item(2, "Математика", "№6"),
        _item(3, "Физика", "параграф 3"),
    ]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    assert "<b>Математика</b>" in text
    assert "<b>Физика</b>" in text
    assert "1. №5" in text
    assert "2. №6" in text
    assert "3. параграф 3" in text
    # Нумерация сквозная, предмет идёт отдельной строкой-заголовком.
    assert text.index("<b>Математика</b>") < text.index("<b>Физика</b>")
    assert keyboard is not None
    assert len(keyboard.inline_keyboard) == 3


def test_subject_none_grouped_last_with_label() -> None:
    items = [
        _item(1, None, "без предмета"),
        _item(2, "Физика", "параграф 3"),
    ]

    text, _ = format_homework_list(items, telegram_user_id=100)

    assert "<b>Без предмета</b>" in text
    # Даже если задание без предмета пришло первым, группа уходит вниз.
    assert text.index("<b>Физика</b>") < text.index("<b>Без предмета</b>")
    assert "1. параграф 3" in text
    assert "2. без предмета" in text


def test_empty_list_returns_message_without_keyboard() -> None:
    text, keyboard = format_homework_list([], telegram_user_id=100)

    assert text == "Заданий пока нет."
    assert keyboard is None


def test_deadline_rendered_as_day_month() -> None:
    items = [_item(1, "Математика", "№5", deadline="2026-10-05")]

    text, _ = format_homework_list(items, telegram_user_id=100)

    assert "до 05.10" in text


def test_checkmark_only_for_current_user() -> None:
    items = [
        _item(1, "Математика", "№5", completed_by=[100]),
        _item(2, "Математика", "№6", completed_by=[999]),
    ]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    # ✅ стоит у строки, выполненной именно этим пользователем.
    assert "1. №5 ✅" in text
    assert "2. №6 ✅" not in text
    # Кнопка выполненного задания — «↩️», невыполненного — «✅».
    labels = [row[0].text for row in keyboard.inline_keyboard]
    assert labels[0].startswith("↩️ 1. №5")
    assert labels[1].startswith("✅ 2. №6")


def test_callback_data_contains_item_id() -> None:
    items = [_item(42, "Математика", "№5")]

    _, keyboard = format_homework_list(items, telegram_user_id=100)

    assert keyboard.inline_keyboard[0][0].callback_data == "toggle:42"


def test_html_escaped_in_subject_and_description() -> None:
    items = [_item(1, "<b>&x</b>", "5 < 6 & 7 > 3")]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    assert "<b>&lt;b&gt;&amp;x&lt;/b&gt;</b>" in text
    assert "5 &lt; 6 &amp; 7 &gt; 3" in text
    # В подписи кнопки тоже нет сырого HTML.
    assert "<" not in keyboard.inline_keyboard[0][0].text


def test_limit_truncates_and_shows_counter() -> None:
    items = [_item(i, "Математика", f"задание {i}") for i in range(1, 6)]

    text, keyboard = format_homework_list(items, telegram_user_id=100, limit=2)

    assert "1. задание 1" in text
    assert "2. задание 2" in text
    assert "3. задание 3" not in text
    assert "Показаны первые 2 из 5" in text
    assert len(keyboard.inline_keyboard) == 2


def test_long_description_is_truncated_in_text_and_button() -> None:
    long_description = "Д" * 300
    items = [_item(1, "Математика", long_description)]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    assert "…" in text
    # В тексте описание урезано до 100 символов + многоточие.
    assert ("Д" * DESCRIPTION_TEXT_LIMIT + "…") in text
    assert ("Д" * (DESCRIPTION_TEXT_LIMIT + 1)) not in text
    # Подпись кнопки короче и тоже обрезана.
    assert keyboard.inline_keyboard[0][0].text.endswith("…")
    assert len(keyboard.inline_keyboard[0][0].text) < 40


def test_many_long_items_stay_within_telegram_limit() -> None:
    items = [_item(i, "Математика", "Д" * 500) for i in range(1, 200)]

    text, keyboard = format_homework_list(items, telegram_user_id=100, limit=100)

    assert len(text) <= TEXT_LIMIT
    # Подпись показывает, сколько реально влезло, а не запрошенный лимит.
    assert "Показаны первые" in text
    assert f"из {len(items)}" in text
    shown = len(keyboard.inline_keyboard)
    assert f"Показаны первые {shown} из {len(items)}" in text


def test_format_deadline_variants() -> None:
    assert format_deadline("2026-10-05") == "05.10"
    assert format_deadline(date(2026, 1, 9)) == "09.01"
    assert format_deadline(None) is None
    assert format_deadline("не дата") is None
