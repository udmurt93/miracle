"""Тесты чистого форматирования списка ДЗ (bot/formatting.py)."""

from __future__ import annotations

from datetime import date

import pytest

from bot.formatting import (
    DESCRIPTION_TEXT_LIMIT,
    EMPTY_ACTUAL_LIST_TEXT,
    EMPTY_ARCHIVE_LIST_TEXT,
    EMPTY_LIST_TEXT,
    SEARCH_EMPTY_RESULTS_TEXT,
    MEMBER_NAME_BUTTON_LIMIT,
    PERSONAL_MARK,
    PERSONAL_MARK_COMPACT,
    SCHEDULE_BIWEEKLY_HEADER,
    SCHEDULE_DAY_EMPTY_TEXT,
    SCHEDULE_IMPORT_EVEN_HEADER,
    SCHEDULE_IMPORT_ODD_HEADER,
    SCHEDULE_NO_PARITY_LESSONS_TEXT,
    SCHEDULE_NOT_CONFIGURED_TEXT,
    SCHEDULE_OUTSIDE_HEADER,
    SCHEDULE_PARITY_UNUSED_HINT,
    SCHEDULE_SUBJECT_BUTTON_LIMIT,
    SCHEDULE_WEEK_EMPTY_TEXT,
    TEXT_LIMIT,
    format_deadline,
    format_group_screen,
    format_group_settings,
    format_homework_attachments_screen,
    format_homework_card,
    format_homework_deadline_menu,
    format_homework_delete_confirm,
    format_homework_draft,
    format_homework_edit_menu,
    format_homework_edit_manual_fallback,
    format_homework_edit_preview,
    format_homework_list,
    format_homework_manual_draft,
    format_member_name,
    format_members,
    format_schedule_day,
    format_schedule_day_edit,
    format_schedule_day_fill_preview,
    format_schedule_day_edit_view,
    format_schedule_delete_confirm,
    format_schedule_draft,
    format_schedule_empty,
    format_schedule_manage_text,
    format_schedule_week,
    format_search_results,
    parse_deadline_input,
)


def _item(
    id: int,
    subject: str | None,
    description: str,
    deadline: str | None = None,
    completed_by: list[int] | None = None,
    attachments: list[dict] | None = None,
) -> dict:
    return {
        "id": id,
        "subject": subject,
        "description": description,
        "deadline": deadline,
        "completed_by": completed_by or [],
        "attachments": attachments or [],
    }


def _attachment(file_id: str = "AgAC-photo", file_type: str = "photo") -> dict:
    return {"telegram_file_id": file_id, "file_type": file_type}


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
    # Кнопка строки ведёт в карточку и не дублирует отметку.
    labels = [row[0].text for row in keyboard.inline_keyboard]
    assert labels[0] == "📋 1. №5"
    assert labels[1] == "📋 2. №6"


def test_callback_data_contains_item_id() -> None:
    items = [_item(42, "Математика", "№5")]

    _, keyboard = format_homework_list(items, telegram_user_id=100)

    assert keyboard.inline_keyboard[0][0].callback_data == "hw_card:42:0:subject:0:list"


# --- вложения в списке (Шаг 12.2) ---


def test_item_with_attachments_gets_mark_in_text() -> None:
    items = [
        _item(1, "Математика", "№5", attachments=[_attachment(), _attachment("BQAC-doc", "document")]),
        _item(2, "Математика", "№6"),
    ]

    text, _ = format_homework_list(items, telegram_user_id=100)

    assert "1. №5 📎2" in text
    # У задания без вложений пометки нет.
    assert "2. №6 📎" not in text


def test_attachment_button_not_duplicated_in_list() -> None:
    items = [
        _item(1, "Математика", "№5", attachments=[_attachment(), _attachment("BQAC-doc", "document")]),
        _item(2, "Математика", "№6"),
    ]

    _, keyboard = format_homework_list(items, telegram_user_id=100)

    # В списке одна кнопка на задание: файлы открываются в карточке.
    assert [[button.text for button in row] for row in keyboard.inline_keyboard] == [
        ["📋 1. №5"],
        ["📋 2. №6"],
    ]


def test_attachment_mark_counts_only_this_item() -> None:
    items = [
        _item(1, "Физика", "параграф 3", attachments=[_attachment()]),
        _item(2, "Физика", "параграф 4", attachments=[]),
        _item(3, "Физика", "параграф 5", attachments=[_attachment(), _attachment()]),
    ]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    assert "1. параграф 3 📎1" in text
    assert "2. параграф 4 📎" not in text
    assert "3. параграф 5 📎2" in text
    assert [len(row) for row in keyboard.inline_keyboard] == [1, 1, 1]


def test_html_escaped_in_subject_and_description() -> None:
    items = [_item(1, "<b>&x</b>", "5 < 6 & 7 > 3")]

    text, keyboard = format_homework_list(items, telegram_user_id=100)

    assert "<b>&amp;x</b>" in text
    assert "5 &lt; 6 &amp; 7 &gt; 3" in text
    # Текст инлайн-кнопки Telegram не разбирает как HTML, поэтому подпись
    # получает сырое описание: иначе «&amp;» показывался бы буквально.
    assert keyboard.inline_keyboard[0][0].text == "📋 1. 5 < 6 & 7 > 3"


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


# --- предпросмотр черновика ДЗ ---


def _draft(
    subject: str | None = "Математика",
    description: str | None = "№5, стр. 12",
    deadline: str | None = "2026-10-05",
    needs_clarification: bool = False,
    clarification_question: str | None = None,
    is_duplicate: bool = False,
    duplicate_description: str | None = None,
    deadline_from_schedule: bool = False,
) -> dict:
    return {
        "subject": subject,
        "description": description,
        "deadline": deadline,
        "needs_clarification": needs_clarification,
        "clarification_question": clarification_question,
        "is_duplicate": is_duplicate,
        "duplicate_description": duplicate_description,
        "deadline_from_schedule": deadline_from_schedule,
    }


def test_draft_shows_subject_description_and_deadline() -> None:
    text = format_homework_draft(_draft())

    assert "Понял так:" in text
    assert "Предмет: Математика" in text
    assert "Задание: №5, стр. 12" in text
    assert "Срок: 05.10" in text


def test_draft_marks_deadline_taken_from_schedule() -> None:
    """Срок подставлен по расписанию — говорим это прямо, а не как обычную дату."""
    text = format_homework_draft(
        _draft(deadline="2026-11-17", deadline_from_schedule=True)
    )

    assert "Срок: 17.11 (по расписанию)" in text


def test_draft_deadline_without_schedule_flag_is_plain() -> None:
    text = format_homework_draft(_draft(deadline_from_schedule=False))

    assert "Срок: 05.10" in text
    assert "по расписанию" not in text


def test_draft_without_deadline_ignores_schedule_flag() -> None:
    """Флаг без даты ничего не добавляет: показываем «не указан»."""
    text = format_homework_draft(
        _draft(deadline=None, deadline_from_schedule=True)
    )

    assert "Срок: не указан" in text
    assert "по расписанию" not in text



def test_draft_without_subject_and_deadline_uses_placeholders() -> None:
    text = format_homework_draft(
        _draft(subject=None, deadline=None, description="")
    )

    assert "Предмет: предмет не определён" in text
    assert "Срок: не указан" in text


def test_draft_shows_clarification_question() -> None:
    text = format_homework_draft(
        _draft(
            subject=None,
            needs_clarification=True,
            clarification_question="По какому предмету?",
        )
    )

    assert "По какому предмету?" in text


def test_draft_shows_existing_description_for_duplicate() -> None:
    text = format_homework_draft(
        _draft(is_duplicate=True, duplicate_description="Стр. 10, №5")
    )

    assert "Похоже, это уже было: Стр. 10, №5" in text


def test_draft_duplicate_falls_back_to_current_description() -> None:
    text = format_homework_draft(
        _draft(is_duplicate=True, duplicate_description=None)
    )

    assert "Похоже, это уже было: №5, стр. 12" in text


def test_draft_html_escaped_in_all_llm_fields() -> None:
    text = format_homework_draft(
        _draft(
            subject="<b>Математика</b>",
            description="5 & 6",
            needs_clarification=True,
            clarification_question="<i>что?</i>",
        )
    )

    assert "<b>Математика</b>" not in text
    assert "Математика" in text
    assert "5 &amp; 6" in text
    assert "<i>что?</i>" not in text
    assert "что?" in text


def test_draft_long_description_is_truncated() -> None:
    text = format_homework_draft(_draft(description="я" * 500))

    assert "…" in text
    assert len(text) < 500


def test_draft_without_attachments_has_no_attachments_line() -> None:
    """По умолчанию строки о вложениях нет — предпросмотр как до 12.2."""
    text = format_homework_draft(_draft())

    assert "Вложения" not in text


def test_draft_shows_attachments_count() -> None:
    text = format_homework_draft(_draft(), attachments_count=2)

    assert "Вложения: 2 шт." in text
    # Строка идёт после срока, а не вместо него.
    assert text.index("Срок:") < text.index("Вложения: 2 шт.")

    # Ноль вложений (и отрицательное значение) строку не добавляют.
    assert "Вложения" not in format_homework_draft(_draft(), attachments_count=0)


# --- ручное заполнение без LLM (Шаг 29.5b) ---


def test_manual_draft_text_shows_title_and_fields() -> None:
    text = format_homework_manual_draft(_draft())

    assert "Не удалось распознать задание. Заполните поля вручную." in text
    assert "Предмет: Математика" in text
    assert "Задание: №5, стр. 12" in text
    assert "Срок: 05.10" in text


def test_manual_draft_placeholders_for_empty_fields() -> None:
    text = format_homework_manual_draft(
        _draft(subject=None, description="", deadline=None)
    )

    assert "Предмет: не указан" in text
    assert "Задание: не заполнено" in text
    assert "Срок: не указан" in text


def test_manual_draft_shows_scope_and_attachments() -> None:
    text = format_homework_manual_draft(
        _draft(), attachments_count=1, scope="personal", can_toggle_scope=True
    )

    assert "👤 Только для себя" in text
    assert "Вложения: 1 шт." in text


def test_manual_draft_without_publication_right_is_personal_only() -> None:
    text = format_homework_manual_draft(
        _draft(), scope="personal", can_toggle_scope=False
    )

    assert "личное задание (видно только вам)" in text.casefold()
    assert "Сделать" not in text


def test_manual_draft_html_escaped() -> None:
    text = format_homework_manual_draft(
        _draft(subject="<b>Математика</b>", description="5 & 6")
    )

    assert "Математика" in text
    assert "&lt;b&gt;" not in text
    assert "5 &amp; 6" in text


# --- состав группы и права ---


def _member(
    telegram_user_id: int,
    full_name: str | None,
    is_owner: bool = False,
    can_post: bool = False,
) -> dict:
    return {
        "telegram_user_id": telegram_user_id,
        "full_name": full_name,
        "is_owner": is_owner,
        "can_post": can_post,
    }


def test_members_show_roles_and_back_button() -> None:
    members = [
        _member(1001, "Иван", is_owner=True, can_post=True),
        _member(1002, "Пётр"),
    ]

    text, keyboard = format_members(members)

    assert "1. Иван — 👑 владелец" in text
    assert "2. Пётр — 👀 только чтение" in text
    assert _buttons(keyboard) == ["grp:back"]


def test_members_empty_group_has_placeholder() -> None:
    text, keyboard = format_members([])

    assert "В группе пока только вы." in text
    assert _buttons(keyboard) == ["grp:back"]


def test_members_missing_name_uses_placeholder() -> None:
    members = [_member(1001, None, is_owner=True)]

    text, _ = format_members(members)

    assert "1. ID 1001 — 👑 владелец" in text


def test_members_html_escaped_in_text() -> None:
    members = [_member(1001, "<b>Иван & Co</b>", is_owner=True)]

    text, _ = format_members(members)

    assert "Иван &amp; Co" in text
    assert "<b>Иван & Co</b>" not in text
    assert "&lt;b&gt;" not in text


def test_members_can_post_role_mark() -> None:
    members = [_member(1001, "Иван", can_post=True)]

    text, _ = format_members(members)

    assert "Иван — ✏️ ведёт ДЗ группы" in text


# --- расписание ---


def _slot(
    entry_id: int, weekday: int, subject: str, week_type: str | None = "every"
) -> dict:
    """Один слот расписания в форме ответа `ScheduleEntryOut`.

    `week_type=None` — ответ бэкенда до Шага 13.2, где поля ещё не было.
    """
    entry = {"id": entry_id, "weekday": weekday, "subject": subject}
    if week_type is not None:
        entry["week_type"] = week_type
    return entry


def _buttons(markup) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_schedule_week_groups_entries_by_weekday() -> None:
    entries = [
        _slot(1, 0, "Математика"),
        _slot(2, 2, "Физика"),
        _slot(3, 0, "Химия"),
    ]

    text, keyboard = format_schedule_week(entries)

    assert "📅 <b>Эта неделя · " in text
    assert "Показываю: 👥 Общее" in text
    assert "<b>Понедельник</b>" in text
    assert "<b>Среда</b>" in text
    assert "• Математика" in text
    assert "• Химия" in text
    # День-заголовок идёт перед своими предметами, дни — по возрастанию номера.
    assert text.index("<b>Понедельник</b>") < text.index("• Математика")
    assert text.index("<b>Понедельник</b>") < text.index("<b>Среда</b>")
    # Недельный просмотр — только навигация: 4 вкладки, область и настройка.
    assert len(keyboard.inline_keyboard) == 4
    assert _buttons(keyboard) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:this_week",
        "sched_view:next_week",
        "sched_scope:group:this_week",
        "sched_scope:personal:this_week",
        "sched_cfg",
    ]


def test_schedule_week_marks_active_tab() -> None:
    _, keyboard = format_schedule_week([], active="week")

    # Старый callback `week` — алиас «Эта неделя».
    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "Сегодня",
        "Завтра",
    ]
    assert [button.text for button in keyboard.inline_keyboard[1]] == [
        "• Эта неделя •",
        "Следующая неделя",
    ]


def test_schedule_week_empty_text_and_nav() -> None:
    text, keyboard = format_schedule_week([])

    # Вся область пуста — это «не настроено», а не «занятия не проводятся».
    assert SCHEDULE_NOT_CONFIGURED_TEXT in text
    assert SCHEDULE_NO_PARITY_LESSONS_TEXT not in text
    assert _buttons(keyboard)[-1] == "sched_cfg"


def test_schedule_week_marks_days_without_lessons() -> None:
    """Пустой день недели подписан, когда расписание вообще настроено."""
    today = date(2026, 11, 25)  # среда
    entries = [_slot(1, 0, "Математика")]

    text, _ = format_schedule_week(entries, today=today)

    assert "<b>Понедельник</b> · 23.11" in text
    assert "• Математика" in text
    # Дни без пар — короткой строкой с датой, без «•».
    assert "<b>Вторник</b> · 24.11 — Пар нет." in text
    assert "<b>Воскресенье</b> · 29.11 — Пар нет." in text


def test_schedule_week_does_not_mark_empty_days_when_truncated() -> None:
    """Если часть пар не влезла, «Пар нет.» по дням не показываем."""
    entries = [_slot(index, index - 1, f"Предмет {index}") for index in range(1, 5)]

    text, _ = format_schedule_week(entries, limit=2)

    assert "Пар нет." not in text
    assert "Показаны первые 2 из 4" in text


def test_schedule_week_configured_but_empty_week_has_no_day_labels() -> None:
    """Пустая неделя при настроенном расписании — одна подпись, без 7 строк."""
    entries = [_slot(1, 0, "Математика", week_type="odd")]

    text, _ = format_schedule_week(
        entries,
        schedule_mode="biweekly",
        current_week_parity="even",
        today=date(2026, 11, 25),
    )

    assert SCHEDULE_WEEK_EMPTY_TEXT in text
    assert "Пар нет." not in text


def test_schedule_week_outside_homework_shown_once_on_last_page() -> None:
    today = date(2026, 11, 25)
    entries = [_slot(index, 0, f"Предмет {index}") for index in range(8)]
    items = [_item(1, "Биология", "доклад", deadline="2026-11-25")]

    first, _ = format_schedule_week(
        entries, homework_items=items, today=today, page=1, page_size=3
    )
    last, _ = format_schedule_week(
        entries, homework_items=items, today=today, page=3, page_size=3
    )

    assert "Страница 1 из 3" in first
    assert SCHEDULE_OUTSIDE_HEADER not in first
    assert "Страница 3 из 3" in last
    assert SCHEDULE_OUTSIDE_HEADER in last


def test_schedule_week_has_no_delete_or_add_buttons() -> None:
    """Удаление слотов переехало на экран правки дня."""
    entries = [_slot(7, 2, "Математика")]

    _, keyboard = format_schedule_week(entries)

    callbacks = _buttons(keyboard)
    assert not any(callback.startswith("sched_del") for callback in callbacks)
    assert "sched_add:start" not in callbacks


def test_schedule_week_strips_accidental_html() -> None:
    entries = [_slot(1, 0, "A&B <b>")]

    text, _ = format_schedule_week(entries)

    assert "• A&amp;B" in text
    assert "&lt;b&gt;" not in text


def test_schedule_week_limit_truncates_and_shows_counter() -> None:
    entries = [_slot(index, index - 1, f"Предмет {index}") for index in range(1, 5)]

    text, _ = format_schedule_week(entries, limit=2)

    assert "• Предмет 1" in text
    assert "• Предмет 2" in text
    assert "Предмет 3" not in text
    assert "Показаны первые 2 из 4" in text


def test_schedule_week_text_respects_telegram_limit() -> None:
    """Длинные названия не должны давать «Message is too long» (4096)."""
    entries = [_slot(index, index % 7, "М" * 200) for index in range(40)]

    text, _ = format_schedule_week(entries)

    assert len(text) <= TEXT_LIMIT
    assert "Показаны первые" in text


def test_schedule_week_unknown_weekday_rendered_as_is() -> None:
    """Битые данные не роняют форматтер: день показываем как пришёл."""
    text, _ = format_schedule_week([_slot(1, 9, "Математика")])

    assert "<b>9</b>" in text
    assert "• Математика" in text


def test_schedule_week_personal_source() -> None:
    text, _ = format_schedule_week([_slot(1, 0, "Математика")], is_personal=True)

    assert "Показываю: 👤 Личное" in text
    assert "Показываю: 👥 Общее" not in text


# --- режимы расписания и чётность недель (Шаг 13.3) ---


def test_schedule_weekly_has_no_mode_header() -> None:
    """В режиме одной недели шапки нет: это режим по умолчанию."""
    text, _ = format_schedule_week([_slot(1, 0, "Математика")])

    assert SCHEDULE_BIWEEKLY_HEADER not in text


@pytest.mark.parametrize(
    ("parity", "word"),
    [("odd", "нечётная"), ("even", "чётная")],
)
def test_schedule_biweekly_header_shows_week_parity(parity, word) -> None:
    entries = [_slot(1, 0, "Физкультура", week_type="odd")]

    text, _ = format_schedule_week(
        entries,
        schedule_mode="biweekly",
        current_week_parity=parity,
    )

    lines = text.split("\n")
    assert any(line.startswith("📅 <b>Эта неделя · ") for line in lines)
    # Чётность — короткой строкой без повторения периода.
    assert f"{word.capitalize()} неделя" in lines
    assert not any(line.startswith("Текущая неделя:") for line in lines)


def test_schedule_biweekly_shows_only_week_parity_without_tags() -> None:
    """В двухнедельном режиме вкладка показывает только пары своей чётности."""
    entries = [
        _slot(1, 0, "Физкультура", week_type="odd"),
        _slot(2, 0, "Химия", week_type="even"),
        _slot(3, 0, "Математика", week_type="every"),
    ]

    text, _ = format_schedule_week(
        entries, schedule_mode="biweekly", current_week_parity="odd"
    )

    assert "• Физкультура" in text
    assert "• Математика" in text
    assert "Химия" not in text
    # Метки чётности у каждой пары больше не нужны — она сказана в заголовке.
    assert "(нечёт)" not in text
    assert "(чёт)" not in text


def test_schedule_next_week_shows_opposite_parity() -> None:
    entries = [
        _slot(1, 0, "Физкультура", week_type="odd"),
        _slot(2, 0, "Химия", week_type="even"),
        _slot(3, 0, "Математика", week_type="every"),
    ]

    text, keyboard = format_schedule_week(
        entries,
        schedule_mode="biweekly",
        current_week_parity="odd",
        active="next_week",
    )

    assert "📅 <b>Следующая неделя · " in text
    assert "Чётная неделя" in text
    assert "• Химия" in text
    assert "• Математика" in text
    assert "Физкультура" not in text
    assert keyboard.inline_keyboard[1][1].text == "• Следующая неделя •"


def test_schedule_weeks_show_real_dates_and_filter_homework() -> None:
    """Недельные вкладки берут даты Пн–Вс и задания только этой недели."""
    monday = date(2026, 10, 5)
    entries = [_slot(1, 0, "Математика"), _slot(2, 2, "Физика")]
    homework = [
        _item(10, "Математика", "№5", deadline="2026-10-05"),
        _item(11, "Физика", "параграф", deadline="2026-10-07"),
        _item(12, "История", "доклад", deadline="2026-10-06"),
        _item(13, "Физика", "следующая", deadline="2026-10-12"),
    ]

    text, _ = format_schedule_week(
        entries,
        homework_items=homework,
        telegram_user_id=100,
        today=monday,
    )

    assert "05.10 – 11.10" in text
    assert "<b>Понедельник</b> · 05.10" in text
    assert "<b>Среда</b> · 07.10" in text
    assert "└ №5" in text
    assert "└ параграф" in text
    # Задание на день без пары — в блоке «Вне пар».
    assert SCHEDULE_OUTSIDE_HEADER in text
    assert "[История] доклад" in text
    # Срок из следующей недели в этой вкладке не показывается.
    assert "следующая" not in text


def test_schedule_weekly_with_parity_slots_shows_hint() -> None:
    """Слоты odd/even остались после переключения на одну неделю."""
    entries = [
        _slot(1, 0, "Физкультура", week_type="odd"),
        _slot(2, 1, "Математика", week_type="every"),
    ]

    text, _ = format_schedule_week(entries, schedule_mode="weekly")

    assert SCHEDULE_PARITY_UNUSED_HINT in text
    # Пояснение — внизу текста, после самих слотов.
    assert text.index("• Математика") < text.index(SCHEDULE_PARITY_UNUSED_HINT)


def test_schedule_weekly_without_parity_slots_has_no_hint() -> None:
    text, _ = format_schedule_week([_slot(1, 0, "Математика", week_type="every")])

    assert SCHEDULE_PARITY_UNUSED_HINT not in text


def test_schedule_old_response_without_week_type_has_no_hint() -> None:
    """Ответ бэкенда до 13.2 не содержит week_type — ни пометок, ни пояснения."""
    text, _ = format_schedule_week([_slot(1, 0, "Математика", week_type=None)])

    assert "• Математика" in text
    assert SCHEDULE_PARITY_UNUSED_HINT not in text


# --- экран «расписания нет» (Шаг 14.3а) ---


def test_format_schedule_empty_group_scope_keeps_navigation() -> None:
    text, keyboard = format_schedule_empty(is_owner=True)

    # Пустая группа — root-экран: вкладки и область на месте, «Назад» нет.
    assert "📅 <b>Расписание</b>" in text
    assert "Показываю: 👥 Общее" in text
    assert SCHEDULE_NOT_CONFIGURED_TEXT in text
    assert len(keyboard.inline_keyboard) == 4
    assert _buttons(keyboard) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:this_week",
        "sched_view:next_week",
        "sched_scope:group:today",
        "sched_scope:personal:today",
        "sched_cfg",
    ]


def test_format_schedule_empty_personal_offers_copy_and_create() -> None:
    text, keyboard = format_schedule_empty(
        is_owner=False,
        scope="personal",
        has_group=True,
        has_personal=False,
    )

    assert "Показываю: 👤 Личное" in text
    assert SCHEDULE_NOT_CONFIGURED_TEXT in text
    callbacks = _buttons(keyboard)
    assert "sched_copy" in callbacks
    assert "sched_cfg:personal" in callbacks
    # Пустое личное не подменяется общим и не теряет навигацию.
    assert keyboard.inline_keyboard[3][0].text == "📋 Скопировать из группы"
    assert len(keyboard.inline_keyboard) == 5


def test_format_schedule_empty_personal_without_group_has_no_copy() -> None:
    _, keyboard = format_schedule_empty(
        is_owner=False, scope="personal", has_group=False
    )

    callbacks = _buttons(keyboard)
    assert "sched_copy" not in callbacks
    assert "sched_cfg:personal" in callbacks


# --- просмотр дня (Шаг 14.3а) ---

TODAY = date(2026, 11, 25)  # среда


def test_format_schedule_day_attaches_homework_under_pair() -> None:
    entries = [_slot(1, 2, "Математика"), _slot(2, 2, "Физика")]
    items = [
        _item(1, "Математика", "№5", deadline="2026-11-25", completed_by=[100]),
        _item(
            2,
            "математика",
            "№6",
            deadline="2026-11-25",
            attachments=[_attachment()],
        ),
        _item(3, "Физика", "параграф 3", deadline="2026-11-25"),
    ]

    text, _ = format_schedule_day(
        entries,
        items,
        100,
        target_date=TODAY,
        view_mode="today",
        is_personal=True,
    )

    assert "📅 <b>Среда, 25.11</b>" in text
    assert "Показываю: 👤 Личное" in text
    # Задания стоят между парами и под своим предметом.
    assert (
        text.index("<b>• Математика</b>")
        < text.index("└ №5")
        < text.index("<b>• Физика</b>")
    )
    assert "└ №5 ✅" in text
    assert "└ №6 📎1" in text
    assert "└ параграф 3" in text


def test_format_schedule_day_keeps_unpaired_homework_in_outside_block() -> None:
    entries = [_slot(1, 2, "Математика")]
    items = [
        _item(1, "Математика", "№5", deadline="2026-11-25"),
        _item(2, "Биология", "доклад", deadline="2026-11-25"),
        _item(3, None, "прочитать главу", deadline="2026-11-25"),
    ]

    text, _ = format_schedule_day(
        entries, items, 100, target_date=TODAY, view_mode="today", is_personal=False
    )

    assert SCHEDULE_OUTSIDE_HEADER in text
    outside = text.split(SCHEDULE_OUTSIDE_HEADER, 1)[1]
    assert "[Биология] доклад" in outside
    assert "прочитать главу" in outside
    # Привязанное к паре задание в блок «Вне пар» не дублируется.
    assert "└ №5" in text
    assert "[Математика] №5" not in text


def test_format_schedule_day_empty_day() -> None:
    text, keyboard = format_schedule_day(
        [], [], 100, target_date=TODAY, view_mode="today", is_personal=False
    )

    assert SCHEDULE_DAY_EMPTY_TEXT in text
    assert len(keyboard.inline_keyboard) == 4


def test_format_schedule_day_duplicate_subject_attaches_to_last_pair_once() -> None:
    entries = [_slot(1, 2, "Математика"), _slot(2, 2, "Математика")]
    items = [_item(1, "Математика", "№5", deadline="2026-11-25")]

    text, _ = format_schedule_day(
        entries, items, 100, target_date=TODAY, view_mode="today", is_personal=False
    )

    # ДЗ не дублируется и висит под ПОСЛЕДНЕЙ парой предмета.
    assert text.count("└ №5") == 1
    lines = text.split("\n")
    first = lines.index("<b>• Математика</b>")
    second = lines.index("<b>• Математика</b>", first + 1)
    assert second < lines.index("└ №5")


def test_format_schedule_day_filters_by_weekday_and_weekly_week_type() -> None:
    entries = [
        _slot(1, 2, "Математика", week_type="every"),
        _slot(2, 2, "Физкультура", week_type="odd"),
        _slot(3, 3, "История", week_type="every"),
    ]

    text, _ = format_schedule_day(
        entries,
        [],
        100,
        target_date=TODAY,
        view_mode="today",
        is_personal=False,
        schedule_mode="weekly",
    )

    assert "<b>• Математика</b>" in text
    assert "Физкультура" not in text
    assert "История" not in text


def test_format_schedule_day_tomorrow_flips_parity_after_sunday() -> None:
    """Воскресенье → понедельник: у «Завтра» уже другая чётность недели."""
    sunday = date(2026, 11, 22)
    monday = date(2026, 11, 23)
    entries = [
        _slot(1, 0, "Физкультура", week_type="odd"),
        _slot(2, 0, "Химия", week_type="even"),
    ]

    text, _ = format_schedule_day(
        entries,
        [],
        100,
        target_date=monday,
        view_mode="tomorrow",
        is_personal=False,
        schedule_mode="biweekly",
        current_week_parity="odd",  # неделя 16–22 ноября нечётная
        today=sunday,
    )

    # 23 ноября — уже следующая неделя, то есть чётная; период назван явно.
    assert "нечётная неделя" not in text
    assert "Следующая неделя: чётная (23.11–29.11)" in text
    assert "<b>• Химия</b>" in text
    assert "Физкультура" not in text


def test_format_schedule_day_shows_lesson_number_but_not_details() -> None:
    """В чате только номер пары и предмет: время/аудитория/преподаватель — в Mini App."""
    entries = [
        {
            "id": 1,
            "weekday": 2,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 2,
            "lesson_time": "10:10–11:40",
            "room": "А-312",
            "teacher": "Иванов И.И.",
        }
    ]

    text, _ = format_schedule_day(
        entries, [], 100, target_date=TODAY, view_mode="today", is_personal=False
    )

    assert "<b>2. Математика</b>" in text
    assert "10:10" not in text
    assert "А-312" not in text
    assert "Иванов" not in text


def test_format_schedule_day_nav_has_four_tabs_and_no_deletion() -> None:
    text, keyboard = format_schedule_day(
        [_slot(1, 2, "Математика")],
        [],
        100,
        target_date=TODAY,
        view_mode="tomorrow",
        is_personal=False,
    )

    assert len(keyboard.inline_keyboard) == 4
    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "Сегодня",
        "• Завтра •",
    ]
    assert [button.text for button in keyboard.inline_keyboard[1]] == [
        "Эта неделя",
        "Следующая неделя",
    ]
    assert [button.text for button in keyboard.inline_keyboard[2]] == [
        "👥 Общее",
        "👤 Личное",
    ]
    assert _buttons(keyboard) == [
        "sched_view:today",
        "sched_view:tomorrow",
        "sched_view:this_week",
        "sched_view:next_week",
        "sched_scope:group:tomorrow",
        "sched_scope:personal:tomorrow",
        "sched_cfg",
    ]


# --- правка дня (Шаг 14.3а) ---


def test_format_schedule_day_edit_lists_only_selected_day() -> None:
    entries = [
        _slot(1, 2, "Математика"),
        _slot(2, 2, "Физика"),
        _slot(3, 3, "История"),
    ]

    text, keyboard = format_schedule_day_edit(
        entries, weekday=2, scope="group"
    )

    assert "• Математика" in text
    assert "• Физика" in text
    assert "История" not in text
    callbacks = _buttons(keyboard)
    assert callbacks == [
        "sched_del:group:1:2",
        "sched_del:group:2:2",
        "sched_add:group:2",
        "sched_fill:group:2",
        "sched_cfg:group",
    ]


def test_format_schedule_day_edit_personal_callbacks_and_parity() -> None:
    entries = [_slot(1, 2, "Физкультура", week_type="odd")]

    text, keyboard = format_schedule_day_edit(
        entries, weekday=2, scope="personal", schedule_mode="biweekly"
    )

    # В тексте только предмет; чётность осталась в подписи кнопки удаления,
    # чтобы две пары одного дня было легко различить.
    assert "• Физкультура" in text
    assert "(нечёт)" not in text
    assert keyboard.inline_keyboard[0][0].text == "🗑 Физкультура (нечёт)"
    assert keyboard.inline_keyboard[0][0].callback_data == "sched_del:personal:1:2"


def test_format_schedule_day_edit_empty_day() -> None:
    text, keyboard = format_schedule_day_edit([], weekday=4, scope="personal")

    assert "Занятия не проводятся." in text
    assert _buttons(keyboard) == [
        "sched_add:personal:4",
        "sched_fill:personal:4",
        "sched_cfg:personal",
    ]


def test_format_schedule_day_edit_truncates_long_subject_in_button_only() -> None:
    long_subject = "М" * 100

    text, keyboard = format_schedule_day_edit(
        [_slot(1, 0, long_subject)], weekday=0, scope="group"
    )

    assert long_subject in text
    assert keyboard.inline_keyboard[0][0].text == (
        "🗑 " + "М" * SCHEDULE_SUBJECT_BUTTON_LIMIT + "…"
    )


def test_format_schedule_manage_text_group_weekly() -> None:
    text = format_schedule_manage_text(
        "group",
        schedule_mode="weekly",
        current_week_parity=None,
        has_group=True,
        has_personal=False,
    )

    assert "Общее расписание" in text
    assert "Показываю: 👥 Общее" in text
    assert "Режим: одна неделя" in text
    assert "Эти пары видят все участники группы." in text
    assert "Пары с пометкой (чёт)/(нечёт) останутся" in text


def test_format_schedule_manage_text_personal_biweekly() -> None:
    text = format_schedule_manage_text(
        "personal",
        schedule_mode="biweekly",
        current_week_parity="even",
        has_group=True,
        has_personal=False,
        today=date(2026, 12, 9),
    )

    assert "Личное расписание" in text
    assert "Показываю: 👤 Личное" in text
    assert "Режим: две недели" in text
    assert "Текущая неделя: чётная (07.12–13.12)" in text
    assert "Своего расписания пока нет." in text
    assert "Можно скопировать пары группы" in text


def test_format_schedule_day_edit_groups_biweekly_and_marks_empty_parity() -> None:
    entries = [
        _slot(1, 2, "Математика", week_type="every"),
        _slot(2, 2, "Физика", week_type="even"),
    ]

    text, keyboard = format_schedule_day_edit(
        entries, weekday=2, scope="group", schedule_mode="biweekly"
    )

    assert text.index("Каждую неделю") < text.index("Чётная неделя")
    assert text.index("Чётная неделя") < text.index("Нечётная неделя")
    assert "• Математика" in text
    assert "• Физика" in text
    assert "Пар нет." in text
    # Пустая группа «нечётная» подписана, но кнопок удаления для неё нет.
    assert _buttons(keyboard) == [
        "sched_del:group:1:2",
        "sched_del:group:2:2",
        "sched_add:group:2",
        "sched_fill:group:2",
        "sched_cfg:group",
    ]


def test_format_schedule_day_edit_view_paginates_and_keeps_scope() -> None:
    entries = [_slot(number, 1, f"Предмет {number}") for number in range(1, 7)]

    text, visible, pages, page = format_schedule_day_edit_view(
        entries,
        weekday=1,
        scope="personal",
        page=1,
        page_size=4,
    )

    assert pages == 2
    assert page == 1
    assert [entry["id"] for entry in visible] == [5, 6]
    assert "Предмет 5" in text
    assert "Предмет 1" not in text
    assert "Страница 2 из 2" in text
    assert "Показываю: 👤 Личное" in text


def test_format_schedule_day_fill_preview_with_parity() -> None:
    text = format_schedule_day_fill_preview(
        [
            {"subject": "Физика", "week_type": "even"},
            {"subject": "История", "week_type": "odd"},
        ],
        weekday=2,
        scope="group",
        schedule_mode="biweekly",
    )

    assert "Будут добавлены пары:" in text
    assert "• Физика (чётная неделя)" in text
    assert "• История (нечётная неделя)" in text


def test_format_schedule_day_fill_preview_empty() -> None:
    text = format_schedule_day_fill_preview(
        [], weekday=2, scope="personal", schedule_mode="weekly"
    )

    assert "Ничего не распознано." in text


def test_format_schedule_delete_confirm_includes_subject() -> None:
    text = format_schedule_delete_confirm(
        "✏️ <b>Среда</b>", subject="Физика"
    )

    assert text.startswith("✏️ <b>Среда</b>")
    assert "Удалить пару «Физика»?" in text


# --- предпросмотр импорта (Шаг 14.3б) ---


def _draft_slot(
    weekday: int, subject: str, week_type: str = "every", is_new: bool = False
) -> dict:
    return {
        "weekday": weekday,
        "subject": subject,
        "week_type": week_type,
        "is_new_subject": is_new,
    }


def test_format_schedule_draft_groups_by_weekday() -> None:
    draft = {
        "slots": [
            _draft_slot(2, "Физика"),
            _draft_slot(0, "Математика"),
            _draft_slot(0, "Химия"),
        ],
        "new_subjects": [],
        "schedule_mode": "weekly",
    }

    text, _ = format_schedule_draft(draft, scope="group", has_existing=True)

    assert "📥 <b>Распознанное расписание</b>" in text
    assert "Область импорта: 👥 Общее" in text
    assert "Распознано пар: 3" in text
    assert "<b>Понедельник</b>" in text
    assert "<b>Среда</b>" in text
    assert text.index("<b>Понедельник</b>") < text.index("• Математика")
    assert text.index("• Математика") < text.index("• Химия")
    assert text.index("<b>Понедельник</b>") < text.index("<b>Среда</b>")


def test_format_schedule_draft_personal_header() -> None:
    text, _ = format_schedule_draft({"slots": []}, scope="personal", has_existing=False)

    assert "Область импорта: 👤 Личное" in text
    assert "Распознано пар: 0" in text
    assert "(для себя)" not in text


def test_format_schedule_draft_marks_week_types_and_new_subjects() -> None:
    draft = {
        "slots": [
            _draft_slot(0, "Физкультура", week_type="odd"),
            _draft_slot(0, "Английский", week_type="even"),
            _draft_slot(0, "История", is_new=True),
        ],
        "new_subjects": ["История"],
    }

    text, _ = format_schedule_draft(draft, scope="group", has_existing=True)

    # Двухнедельный черновик разделён на два чётких блока.
    assert SCHEDULE_IMPORT_ODD_HEADER in text
    assert SCHEDULE_IMPORT_EVEN_HEADER in text
    assert text.index(SCHEDULE_IMPORT_ODD_HEADER) < text.index(SCHEDULE_IMPORT_EVEN_HEADER)

    odd_block, even_block = text.split(SCHEDULE_IMPORT_EVEN_HEADER, 1)
    assert "• Физкультура" in odd_block
    assert "Английский" not in odd_block
    assert "• Английский" in even_block
    assert "Физкультура" not in even_block
    # `every`-слот попадает в обе недели, меток (чёт)/(нечёт) нет.
    assert "• История ✨" in odd_block
    assert "• История ✨" in even_block
    assert "(нечёт)" not in text
    assert "(чёт)" not in text
    assert "✨ Новые предметы (будут созданы): История" in text


def test_format_schedule_draft_weekly_stays_single_list() -> None:
    draft = {
        "slots": [
            _draft_slot(0, "Математика"),
            _draft_slot(2, "Физика"),
        ]
    }

    text, _ = format_schedule_draft(draft, scope="group", has_existing=False)

    assert SCHEDULE_IMPORT_ODD_HEADER not in text
    assert SCHEDULE_IMPORT_EVEN_HEADER not in text
    assert "<b>Понедельник</b>" in text
    assert "<b>Среда</b>" in text


def test_format_schedule_draft_shows_lesson_number_but_not_details() -> None:
    draft = {
        "slots": [
            {
                **_draft_slot(0, "Математика"),
                "lesson_number": 1,
                "lesson_time": "08:00–09:30",
                "room": "Б-101",
                "teacher": "Петров П.П.",
            }
        ]
    }

    text, _ = format_schedule_draft(draft, scope="group", has_existing=False)

    assert "1. Математика" in text
    assert "08:00" not in text
    assert "Б-101" not in text
    assert "Петров" not in text


def test_format_schedule_draft_escapes_html() -> None:
    draft = {"slots": [_draft_slot(0, "<b>Математика</b> & C++")]}

    text, _ = format_schedule_draft(draft, scope="group", has_existing=False)

    assert "Математика &amp; C++" in text
    assert "&lt;b&gt;" not in text


def test_format_schedule_draft_empty_area_offers_single_save() -> None:
    _, keyboard = format_schedule_draft(
        {"slots": [_draft_slot(0, "Математика")]}, scope="group", has_existing=False
    )

    assert _buttons(keyboard) == [
        "sched_imp:save:append",
        "sched_imp:discard",
        "sched_imp:discard",
    ]
    assert keyboard.inline_keyboard[0][0].text == "✅ Сохранить расписание"
    assert keyboard.inline_keyboard[1][0].text == "◀️ Назад"
    assert keyboard.inline_keyboard[2][0].text == "❌ Отмена"


def test_format_schedule_draft_existing_area_offers_append_and_replace() -> None:
    _, keyboard = format_schedule_draft(
        {"slots": [_draft_slot(0, "Математика")]}, scope="group", has_existing=True
    )

    assert _buttons(keyboard) == [
        "sched_imp:save:append",
        "sched_imp:replace",
        "sched_imp:discard",
        "sched_imp:discard",
    ]
    assert [button.text for button in keyboard.inline_keyboard[0]] == [
        "➕ Дополнить",
        "♻️ Заменить целиком",
    ]


def test_format_schedule_draft_truncates_to_telegram_limit() -> None:
    """Много слотов не должны ломать отправку: текст урезается со счётчиком."""
    slots = [_draft_slot(0, f"Предмет {index:03d}") for index in range(400)]

    text, _ = format_schedule_draft(
        {"slots": slots}, scope="group", has_existing=False
    )

    assert len(text) <= TEXT_LIMIT
    assert "Показаны первые" in text
    assert "из 400" in text



# --- просроченные задания (Шаг 11.2) ---


def test_overdue_uncompleted_item_is_marked() -> None:
    items = [_item(1, "Математика", "№5", deadline="2026-10-05")]

    text, _ = format_homework_list(
        items, telegram_user_id=100, today=date(2026, 10, 6)
    )

    assert "1. №5 до 05.10 ⚠️ (просрочено)" in text


def test_overdue_completed_item_has_only_checkmark() -> None:
    """Сданная работа не помечается просроченной: важен один маркер."""
    items = [
        _item(1, "Математика", "№5", deadline="2026-10-05", completed_by=[100])
    ]

    text, _ = format_homework_list(
        items, telegram_user_id=100, today=date(2026, 10, 6)
    )

    assert "1. №5 до 05.10 ✅" in text
    assert "просрочено" not in text


def test_deadline_today_or_in_future_is_not_overdue() -> None:
    items = [
        _item(1, "Математика", "сегодня", deadline="2026-10-05"),
        _item(2, "Математика", "завтра", deadline="2026-10-06"),
    ]

    text, _ = format_homework_list(
        items, telegram_user_id=100, today=date(2026, 10, 5)
    )

    assert "просрочено" not in text
    assert "1. сегодня до 05.10" in text
    assert "2. завтра до 06.10" in text


def test_item_without_deadline_is_never_overdue() -> None:
    """Без срока задание не бывает просроченным (как и в фильтре бэкенда)."""
    items = [_item(1, "Математика", "№5", deadline=None)]

    text, _ = format_homework_list(
        items, telegram_user_id=100, today=date(2026, 10, 5)
    )

    assert "просрочено" not in text


def test_overdue_mark_ignores_garbage_deadline() -> None:
    items = [_item(1, "Математика", "№5", deadline="не дата")]

    text, _ = format_homework_list(
        items, telegram_user_id=100, today=date(2026, 10, 5)
    )

    assert "просрочено" not in text
    assert "до " not in text


# --- переключатель архива (Шаг 11.2) ---


def test_archive_toggle_adds_show_button_for_actual_list() -> None:
    items = [_item(1, "Математика", "№5")]

    _, keyboard = format_homework_list(
        items,
        telegram_user_id=100,
        include_archived=False,
        show_archive_toggle=True,
    )

    assert keyboard.inline_keyboard[-1][0].text == "🗄 Архив"
    assert keyboard.inline_keyboard[-1][0].callback_data == "list:archive:1"
    # Кнопки заданий остались на месте, переключатель идёт последней строкой.
    assert keyboard.inline_keyboard[0][0].callback_data.startswith("hw_card:1:")


def test_archive_toggle_adds_hide_button_for_archive() -> None:
    items = [_item(1, "Математика", "№5")]

    _, keyboard = format_homework_list(
        items,
        telegram_user_id=100,
        include_archived=True,
        show_archive_toggle=True,
    )

    assert keyboard.inline_keyboard[-1][0].text == "📋 Актуальные"
    assert keyboard.inline_keyboard[-1][0].callback_data == "list:archive:0"


def test_archive_toggle_keeps_keyboard_on_empty_actual_list() -> None:
    """Если все задания ушли в архив, кнопка архива должна остаться."""
    text, keyboard = format_homework_list(
        [],
        telegram_user_id=100,
        include_archived=False,
        show_archive_toggle=True,
    )

    assert text == EMPTY_ACTUAL_LIST_TEXT
    assert keyboard.inline_keyboard[-1][0].callback_data == "list:archive:1"


def test_archive_toggle_on_empty_archive_keeps_plain_text() -> None:
    text, keyboard = format_homework_list(
        [],
        telegram_user_id=100,
        include_archived=True,
        show_archive_toggle=True,
    )

    assert text == EMPTY_ARCHIVE_LIST_TEXT
    assert keyboard.inline_keyboard[-1][0].callback_data == "list:archive:0"


def test_empty_list_without_toggle_keeps_old_behaviour() -> None:
    text, keyboard = format_homework_list([], telegram_user_id=100)

    assert text == EMPTY_LIST_TEXT
    assert keyboard is None


# --- результаты поиска (Шаг 11.2) ---


def test_search_results_empty_reports_nothing_found() -> None:
    text, keyboard = format_search_results([], telegram_user_id=100, query="параграф")

    assert text == SEARCH_EMPTY_RESULTS_TEXT
    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert callbacks == ["search:new", "search:back"]


def test_search_results_render_header_and_items() -> None:
    items = [
        _item(1, "История", "Параграф 12 упр 4", deadline="2026-10-05"),
    ]

    text, keyboard = format_search_results(
        items, telegram_user_id=100, query="параграф", today=date(2026, 10, 6)
    )

    assert text.startswith("🔍 <b>Найдено по запросу «параграф»:</b>\n\n")
    assert "<b>История</b>" in text
    assert "1. Параграф 12 упр 4 до 05.10 ⚠️ (просрочено)" in text
    # Строка результатов открывает общую карточку, а не отдельное действие.
    assert keyboard.inline_keyboard[0][0].callback_data == (
        "hw_card:1:0:subject:0:search"
    )
    # Внизу — только новый запрос и назад.
    assert [
        button.callback_data for button in keyboard.inline_keyboard[-1]
    ] == ["search:new", "search:back"]
    # Переключателя архива в результатах поиска нет.
    assert all(
        button.callback_data != "list:archive:1"
        for row in keyboard.inline_keyboard
        for button in row
    )


def test_search_results_escapes_query_in_header() -> None:
    items = [_item(1, "История", "Параграф 12")]
    text, _ = format_search_results(
        items, telegram_user_id=100, query="<b>&x"
    )

    assert "&amp;x" in text
    assert "<b>&x" not in text
    assert "&lt;b&gt;" not in text


def test_search_results_honour_limit() -> None:
    items = [_item(index, "Математика", f"задание {index}") for index in range(1, 5)]

    text, keyboard = format_search_results(
        items, telegram_user_id=100, query="задание", limit=2
    )

    assert "1. задание 1" in text
    assert "3. задание 3" not in text
    assert "Показаны первые 2 из 4" in text
    # Две строки заданий + ряд навигации.
    assert len(keyboard.inline_keyboard) == 3



# --- Шаг 19: экран группы, настройки и сортировка ---


def _status(**overrides) -> dict:
    status = {
        "invite_code": "ABC1234",
        "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
        "posting_policy": "owner_only",
        "is_owner": True,
        "can_post": True,
    }
    status.update(overrides)
    return status


def test_group_screen_shows_invite_and_member_count() -> None:
    members = [
        _member(1001, "Иван", is_owner=True, can_post=True),
        _member(1002, "Пётр", can_post=True),
        _member(1003, "Аня"),
    ]

    text, keyboard = format_group_screen(_status(), members, "miracle_bot")

    assert "Название: без названия" in text
    assert "Ваша роль: владелец" in text
    assert "Участников: 3" in text
    assert "Код приглашения: <code>ABC1234</code>" in text
    assert "https://t.me/miracle_bot?start=join_ABC1234" in text
    assert "Права на ДЗ: ДЗ ведёт только владелец" in text
    # Состав — на отдельном экране group.members.
    assert "Иван" not in text
    assert _buttons(keyboard) == [
        "grp:members",
        "grp:qr",
        "notif:open",
        "grp:settings",
    ]


def test_group_screen_member_has_no_settings_button() -> None:
    members = [_member(1001, "Иван", is_owner=True, can_post=True)]

    _, keyboard = format_group_screen(
        _status(is_owner=False, can_post=False), members, "miracle_bot"
    )

    assert _buttons(keyboard) == [
        "grp:members",
        "grp:qr",
        "notif:open",
        "grp:leave",
    ]


def test_group_settings_shows_mass_policy_and_owner_transfer() -> None:
    members = [
        _member(1001, "Иван", is_owner=True, can_post=True),
        _member(1002, "Пётр"),
        _member(1003, "Аня", can_post=True),
    ]

    text, keyboard, page, pages = format_group_settings(members, "owner_only")

    assert "⚙️ <b>Настройки группы</b>" in text
    assert "Ведут ДЗ группы: 2 из 3" in text
    assert "Новые участники: 👀 только чтение" in text
    assert "Передача владения" in text
    assert page == 0
    assert pages == 1
    assert _buttons(keyboard) == [
        "spolicy:everyone:0",
        "sowner:list:0",
        "grp:leave",
        "grp:back",
    ]


def test_homework_list_by_deadline_keeps_order_and_marks_overdue() -> None:
    today = date(2026, 10, 10)
    items = [
        _item(1, "Математика", "№5", deadline="2026-10-01"),
        _item(2, "Физика", "лаб 2", deadline="2026-10-12"),
        _item(3, "История", "викторина"),
    ]

    text, keyboard = format_homework_list(
        items,
        100,
        today=today,
        show_archive_toggle=True,
        sort_by="deadline",
        show_sort_toggle=True,
    )

    lines = [line for line in text.splitlines() if line]
    assert lines[0].startswith("1. <b>Математика</b> — №5 до 01.10")
    assert "🔴 просрочено" in lines[0]
    assert lines[1].startswith("2. <b>Физика</b> — лаб 2 до 12.10")
    assert lines[2].startswith("3. <b>История</b> — викторина")
    assert _buttons(keyboard)[-2] == "list:sort:subject:0"
    assert _buttons(keyboard)[-1] == "list:archive:1:deadline"


def test_homework_list_sort_toggle_switches_to_subject_grouping() -> None:
    items = [
        _item(1, "Математика", "№5", deadline="2026-10-01"),
        _item(2, "Физика", "лаб 2"),
    ]

    text, keyboard = format_homework_list(
        items,
        100,
        show_archive_toggle=True,
        sort_by="subject",
        show_sort_toggle=True,
    )

    assert text.splitlines()[0] == "<b>Математика</b>"
    assert _buttons(keyboard)[-2] == "list:sort:deadline:0"


def test_schedule_week_attaches_homework_to_subjects_once() -> None:
    monday = date(2026, 10, 5)
    entries = [
        _slot(1, 0, "Математика"),
        _slot(2, 0, "Физика"),
        _slot(3, 2, "Математика"),
    ]
    homework = [
        _item(10, "Математика", "№5", deadline="2026-10-05"),
        _item(11, "Математика", "реферат", deadline="2026-10-07"),
        _item(12, "История", "викторина", deadline="2026-10-05"),
    ]

    text, _ = format_schedule_week(
        entries,
        homework_items=homework,
        telegram_user_id=100,
        today=monday,
    )

    assert "└ №5" in text
    assert "└ реферат" in text
    # У «Истории» пары в этот день нет — блок «Вне пар».
    assert "[История] викторина" in text
    # Задания не дублируются между днями.
    assert text.count("№5") == 1
    assert text.count("реферат") == 1


def test_schedule_week_duplicate_subject_attaches_to_last_pair() -> None:
    monday = date(2026, 10, 5)
    entries = [
        {
            "id": 1,
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 1,
        },
        {
            "id": 2,
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 3,
        },
    ]
    homework = [_item(10, "Математика", "№5", deadline="2026-10-05")]

    text, _ = format_schedule_week(
        entries, homework_items=homework, telegram_user_id=100, today=monday
    )

    assert text.count("└ №5") == 1
    lines = text.split("\n")
    assert "1. Математика" in lines
    assert "3. Математика" in lines
    assert lines.index("3. Математика") < lines.index("└ №5")



# --- Шаг 23.2: личные ДЗ, правка и удаление ---


def test_personal_item_has_mark_in_subject_list() -> None:
    items = [
        {**_item(1, "Математика", "№5"), "is_personal": True},
        _item(2, "Математика", "№6"),
    ]

    text, _ = format_homework_list(items, telegram_user_id=100)

    assert f"1. №5 {PERSONAL_MARK}" in text
    # У группового задания пометки нет.
    assert f"2. №6 {PERSONAL_MARK}" not in text


def test_personal_item_has_mark_in_urgent_list() -> None:
    items = [{**_item(1, "Физика", "параграф 3"), "is_personal": True}]

    text, _ = format_homework_list(
        items, telegram_user_id=100, sort_by="deadline"
    )

    assert PERSONAL_MARK in text


def test_personal_item_has_compact_mark_in_schedule() -> None:
    today = date(2026, 11, 25)
    items = [
        {**_item(1, "Биология", "доклад"), "deadline": today.isoformat(), "is_personal": True}
    ]

    text, _ = format_schedule_day(
        [], items, 100, target_date=today, view_mode="today", is_personal=False
    )

    assert PERSONAL_MARK_COMPACT in text
    assert PERSONAL_MARK not in text


def test_edit_buttons_only_for_can_edit_items() -> None:
    items = [
        {**_item(1, "Математика", "№5"), "can_edit": True},
        _item(2, "Математика", "№6"),
    ]

    _, keyboard = format_homework_list(items, telegram_user_id=100)

    # В списке действий нет даже у редактируемого задания.
    assert [[button.callback_data for button in row] for row in keyboard.inline_keyboard] == [
        ["hw_card:1:0:subject:0:list"],
        ["hw_card:2:0:subject:0:list"],
    ]

    card_text, card_keyboard = format_homework_card(
        items[0], telegram_user_id=100
    )
    callbacks = [
        button.callback_data
        for row in card_keyboard.inline_keyboard
        for button in row
    ]
    assert "hw_edit:1" in callbacks
    assert any(callback.startswith("hw_del:1") for callback in callbacks)

    # Чужое задание: карточка доступна, но правки/удаления нет.
    _, read_only = format_homework_card(items[1], telegram_user_id=100)
    read_only_callbacks = [
        button.callback_data
        for row in read_only.inline_keyboard
        for button in row
    ]
    assert not any(
        callback.startswith("hw_edit:")
        for callback in read_only_callbacks
    )
    assert not any(
        callback.startswith("hw_del:") for callback in read_only_callbacks
    )


def test_homework_card_shows_contract_fields_and_actions() -> None:
    item = {
        **_item(1, "Математика", "№5", deadline="2026-12-15"),
        "can_edit": True,
        "is_personal": False,
        "attachments": [_attachment()],
    }

    text, keyboard = format_homework_card(
        item,
        telegram_user_id=100,
        archive=True,
        sort_by="subject",
        page=2,
        source="search",
    )

    assert "📋 Задание" in text
    assert "Предмет: Математика" in text
    assert "Описание: №5" in text
    assert "Срок: 15.12.2026" in text
    assert "Область: 👥 групповое" in text
    assert "Статус: ⏳ не выполнено" in text
    assert "Вложения: 1/5" in text
    assert "1. фото" in text

    callbacks = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]
    assert callbacks == [
        "hw_toggle:1:1:subject:2:search",
        "files:1:1:subject:2:search",
        "hw_edit:1",
        "hw_del:1:1:subject:2:search",
        "hw_back:1:subject:2:search",
    ]


def test_homework_card_back_preserves_list_source() -> None:
    item = {**_item(1, "Математика", "№5"), "can_edit": False}

    _, keyboard = format_homework_card(item, telegram_user_id=100)

    callbacks = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]
    assert callbacks[-1] == "hw_back:0:deadline:0:list"
    assert not any(callback.startswith("hw_edit:") for callback in callbacks)
    assert not any(callback.startswith("hw_del:") for callback in callbacks)


def test_homework_files_screen_empty_and_back() -> None:
    item = {**_item(1, "Математика", "№5"), "can_edit": True}

    text, keyboard = format_homework_attachments_screen(
        item, back_callback="hw_files_back:1:0:deadline:0:list"
    )

    assert "Вложений нет" in text
    callbacks = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]
    assert callbacks == ["hw_ed_att_add:1", "hw_files_back:1:0:deadline:0:list"]


def test_homework_files_screen_keeps_list_context_in_actions() -> None:
    """Добавление/удаление из карточки несут контекст списка (Шаг 29.15)."""
    item = {
        **_item(1, "Математика", "№5"),
        "can_edit": True,
        "attachments": [{**_attachment(), "id": 3}],
    }
    context = "1:subject:2:search"

    _, keyboard = format_homework_attachments_screen(
        item,
        back_callback=f"hw_files_back:1:{context}",
        delete_callback_prefix="hw_files_del:",
        context=context,
    )

    callbacks = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]
    assert callbacks == [
        "hw_files_del:1:3:1:subject:2:search",
        "hw_ed_att_add:1:1:subject:2:search",
        "hw_files_back:1:1:subject:2:search",
    ]


def test_edit_menu_shows_fields_and_actions() -> None:
    item = {
        **_item(1, "Математика", "№5", deadline="2026-12-15"),
        "is_personal": True,
        "can_edit": True,
        "attachments": [_attachment(), _attachment("BQAC-doc", "document")],
    }

    text, keyboard = format_homework_edit_menu(item)

    assert "Изменить задание" in text
    assert "🔒 Личное" in text
    assert "Предмет: Математика" in text
    assert "Задание: №5" in text
    assert "Срок: 15.12" in text
    assert "Вложения: 2/5" in text

    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert callbacks == [
        "hw_ed_subj:1",
        "hw_ed_desc:1",
        "hw_ed_date:1",
        "hw_ed_att:1",
        "hw_edit_back",
    ]


def test_edit_menu_escapes_user_text() -> None:
    item = {**_item(1, "<b>x</b>", "5 < 6"), "can_edit": True}

    text, _ = format_homework_edit_menu(item)

    assert "<b>x</b>" not in text
    assert "&lt;b&gt;x&lt;/b&gt;" not in text
    assert "x" in text
    assert "5 &lt; 6" in text


def test_deadline_menu_has_three_modes_and_back() -> None:
    item = {**_item(1, "Математика", "№5", deadline="2026-12-15"), "can_edit": True}

    text, keyboard = format_homework_deadline_menu(item)

    assert "15.12" in text
    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert callbacks == [
        "hw_ed_date_sched:1",
        "hw_ed_date_none:1",
        "hw_ed_date_input:1",
        "hw_edit:1",
    ]


def test_attachments_screen_lists_files_and_hides_add_at_limit() -> None:
    item = {
        **_item(1, "Математика", "№5"),
        "can_edit": True,
        "attachments": [
            {**_attachment(f"file-{i}"), "id": i + 1} for i in range(5)
        ],
    }

    text, keyboard = format_homework_attachments_screen(item)

    assert "Вложения задания" in text
    assert "Файлов: 5/5" in text
    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert "hw_ed_att_add:1" not in callbacks
    assert callbacks[0] == "hw_ed_att_del:1:1"
    assert callbacks[-1] == "hw_edit:1"


def test_attachments_screen_allows_add_under_limit() -> None:
    item = {**_item(1, "Математика", "№5"), "can_edit": True, "attachments": []}

    text, keyboard = format_homework_attachments_screen(item)

    assert "Вложений нет" in text
    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert callbacks == ["hw_ed_att_add:1", "hw_edit:1"]


def test_delete_confirm_has_warning_and_buttons() -> None:
    item = {**_item(7, "Математика", "№5"), "can_edit": True}

    text, keyboard = format_homework_delete_confirm(item)

    assert "Удалить задание?" in text
    assert "№5" in text
    assert "нельзя отменить" in text
    callbacks = [
        button.callback_data for row in keyboard.inline_keyboard for button in row
    ]
    assert callbacks == ["hw_del_ok:7", "hw_del_cancel:7"]


def test_parse_deadline_input_accepts_three_formats() -> None:
    today = date(2026, 1, 10)

    assert parse_deadline_input("15.12.2026", today) == date(2026, 12, 15)
    assert parse_deadline_input("2026-12-15", today) == date(2026, 12, 15)
    # Без года: будущая дата — этот год.
    assert parse_deadline_input("15.12", today) == date(2026, 12, 15)


def test_parse_deadline_input_rolls_past_date_to_next_year() -> None:
    today = date(2026, 12, 20)

    assert parse_deadline_input("15.12", today) == date(2027, 12, 15)


def test_parse_deadline_input_rejects_garbage() -> None:
    assert parse_deadline_input("", date(2026, 1, 10)) is None
    assert parse_deadline_input("завтра", date(2026, 1, 10)) is None
    assert parse_deadline_input("32.13.2026", date(2026, 1, 10)) is None


def test_draft_shows_group_scope_and_toggle_can_be_requested() -> None:
    text = format_homework_draft(_draft(), scope="group", can_toggle_scope=True)

    assert "👥 Для группы" in text


def test_draft_personal_scope_for_non_poster_has_explanation() -> None:
    text = format_homework_draft(
        _draft(), scope="personal", can_toggle_scope=False
    )

    assert "👤 Личное задание (видно только вам)" in text


# --- Шаг 25.2: имена и @username участников ---


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        ({"first_name": "Иван", "username": "ivan"}, "Иван (@ivan)"),
        ({"first_name": "Иван"}, "Иван"),
        ({"username": "ivan"}, "@ivan"),
        ({"telegram_user_id": 1001}, "ID 1001"),
        ({"username": "@ivan"}, "@ivan"),
        ({"telegram_user_id": 1001, "full_name": "Старое Имя"}, "Старое Имя"),
    ],
)
def test_format_member_name_combinations(member: dict, expected: str) -> None:
    assert format_member_name(member) == expected


def test_format_member_name_escapes_html_when_asked() -> None:
    member = {"first_name": "<b>Иван & Co</b>", "username": "iv&an"}

    result = format_member_name(member, escape_html=True)

    assert result == "Иван &amp; Co (@iv&amp;an)"


def test_members_screen_shows_first_name_and_username() -> None:
    members = [
        {
            "telegram_user_id": 1001,
            "full_name": "Иван Иванов",
            "first_name": "Иван",
            "username": "ivan",
            "is_owner": True,
            "can_post": True,
        },
        {
            "telegram_user_id": 1002,
            "full_name": None,
            "first_name": None,
            "username": "petr",
            "is_owner": False,
            "can_post": False,
        },
    ]

    text, _ = format_members(members)

    assert "1. Иван (@ivan) — 👑 владелец" in text
    assert "2. @petr — 👀 только чтение" in text


def test_members_screen_has_only_back_button() -> None:
    members = [
        _member(1001, "Иван", is_owner=True),
        {
            "telegram_user_id": 1002,
            "full_name": None,
            "first_name": "Оченьдлинноеимя" * 5,
            "username": "long_user",
            "is_owner": False,
            "can_post": False,
        },
    ]

    _, keyboard = format_members(members)

    # Управления правами на информационном экране нет — только «Назад».
    assert _buttons(keyboard) == ["grp:back"]


# --- LLM-правка существующего ДЗ (Шаг 29.6b) ---


def test_homework_edit_preview_shows_only_changed_fields() -> None:
    text, keyboard = format_homework_edit_preview(
        {
            "homework_id": 7,
            "has_changes": True,
            "fields": [
                {"field": "subject", "before": "Математика", "after": "Физика"},
                {
                    "field": "description",
                    "before": "№5",
                    "after": "№6",
                },
                {"field": "deadline", "before": "2026-12-15", "after": None},
            ],
        }
    )

    assert "✏️ Предпросмотр изменений" in text
    assert "📚 Предмет: Математика → Физика" in text
    assert "📝 Описание: №5 → №6" in text
    assert "📅 Срок: 15.12 → без срока" in text
    assert _buttons(keyboard) == [
        "homework.edit.preview.apply:7",
        "homework.edit.preview.clarify:7",
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]


def test_homework_edit_preview_escapes_values_and_schedule_flag() -> None:
    text, _ = format_homework_edit_preview(
        {
            "homework_id": 7,
            "has_changes": True,
            "fields": [
                {
                    "field": "description",
                    "before": "<b>старое</b>",
                    "after": "<i>новое</i>",
                },
                {
                    "field": "deadline_from_schedule",
                    "before": False,
                    "after": True,
                },
            ],
        }
    )

    assert "старое" in text
    assert "новое" in text
    assert "&lt;b&gt;" not in text
    assert "&lt;i&gt;" not in text
    assert "📅 Срок: по расписанию" in text


def test_homework_edit_preview_no_changes_has_only_back_and_cancel() -> None:
    text, keyboard = format_homework_edit_preview(
        {
            "homework_id": 7,
            "has_changes": False,
            "fields": [],
        }
    )

    assert "Изменений нет." in text
    assert _buttons(keyboard) == [
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]


def test_homework_edit_manual_fallback_has_field_actions() -> None:
    text, keyboard = format_homework_edit_manual_fallback({"id": 7})

    assert text == "Не удалось распознать правку. Измените поля вручную."
    assert _buttons(keyboard) == [
        "homework.edit.manual.subject:7",
        "homework.edit.manual.description:7",
        "homework.edit.manual.deadline:7",
        "homework.edit.manual.deadline.none:7",
        "homework.edit.preview.back:7",
        "homework.edit.preview.cancel:7",
    ]
