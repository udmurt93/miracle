"""Тесты чистого форматирования списка ДЗ (bot/formatting.py)."""

from __future__ import annotations

from datetime import date

from bot.formatting import (
    DESCRIPTION_TEXT_LIMIT,
    MEMBER_NAME_BUTTON_LIMIT,
    SCHEDULE_EMPTY_TEXT,
    SCHEDULE_SUBJECT_BUTTON_LIMIT,
    TEXT_LIMIT,
    format_deadline,
    format_homework_draft,
    format_homework_list,
    format_members,
    format_schedule,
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
    # Текст инлайн-кнопки Telegram не разбирает как HTML, поэтому подпись
    # получает сырое описание: иначе «&amp;» показывался бы буквально.
    assert keyboard.inline_keyboard[0][0].text == "✅ 1. 5 < 6 & 7 > 3"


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
    assert "&lt;b&gt;Математика&lt;/b&gt;" in text
    assert "5 &amp; 6" in text
    assert "&lt;i&gt;что?&lt;/i&gt;" in text


def test_draft_long_description_is_truncated() -> None:
    text = format_homework_draft(_draft(description="я" * 500))

    assert "…" in text
    assert len(text) < 500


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


def test_members_owner_marked_and_has_no_button() -> None:
    members = [
        _member(1001, "Иван", is_owner=True, can_post=True),
        _member(1002, "Пётр"),
    ]

    text, keyboard = format_members(members, "owner_only")

    assert "1. Иван (владелец)" in text
    assert "2. Пётр" in text
    # У владельца кнопки нет: его право снять нельзя. Остаются кнопка Петра и
    # кнопка политики.
    labels = [row[0].text for row in keyboard.inline_keyboard]
    assert labels == ["🚫 Пётр", "Новым участникам: разрешить добавлять"]
    assert all("Иван" not in label for label in labels)


def test_members_button_carries_new_permission_value() -> None:
    members = [
        _member(1001, "Иван", is_owner=True, can_post=True),
        _member(1002, "Пётр", can_post=True),
        _member(1003, "Аня", can_post=False),
    ]

    _, keyboard = format_members(members, "owner_only")

    buttons = {row[0].callback_data: row[0].text for row in keyboard.inline_keyboard}
    # Кнопка показывает текущее состояние, а callback_data — НОВОЕ значение.
    assert buttons["perm:1002:0"] == "✅ Пётр"
    assert buttons["perm:1003:1"] == "🚫 Аня"


def test_members_missing_name_uses_placeholder() -> None:
    members = [_member(1001, None, is_owner=True)]

    text, keyboard = format_members(members, "owner_only")

    assert "1. Участник 1001 (владелец)" in text
    # Владелец без кнопки: в клавиатуре только кнопка политики.
    assert len(keyboard.inline_keyboard) == 1


def test_members_html_escaped_in_text() -> None:
    members = [_member(1001, "<b>Иван & Co</b>", is_owner=True)]

    text, _ = format_members(members, "owner_only")

    assert "&lt;b&gt;Иван &amp; Co&lt;/b&gt;" in text
    assert "<b>Иван & Co</b>" not in text


def test_members_policy_button_and_line_for_owner_only() -> None:
    members = [_member(1001, "Иван", is_owner=True, can_post=True)]

    text, keyboard = format_members(members, "owner_only")

    assert "Новые участники сразу могут добавлять задания: нет" in text
    policy_button = keyboard.inline_keyboard[-1][0]
    assert policy_button.text == "Новым участникам: разрешить добавлять"
    assert policy_button.callback_data == "policy:everyone"


def test_members_policy_button_and_line_for_everyone() -> None:
    members = [_member(1001, "Иван", is_owner=True, can_post=True)]

    text, keyboard = format_members(members, "everyone")

    assert "Новые участники сразу могут добавлять задания: да" in text
    policy_button = keyboard.inline_keyboard[-1][0]
    assert policy_button.text == "Новым участникам: запретить"
    assert policy_button.callback_data == "policy:owner_only"


def test_members_limit_truncates_and_shows_counter() -> None:
    members = [_member(1001, "Иван", is_owner=True, can_post=True)] + [
        _member(2000 + index, f"Участник {index}") for index in range(1, 5)
    ]

    text, keyboard = format_members(members, "owner_only", limit=2)

    assert "1. Иван (владелец)" in text
    assert "2. Участник 1" in text
    assert "Участник 2" not in text
    assert "Показаны первые 2 из 5" in text
    # Показаны владелец и «Участник 1»; кнопка есть только у второго,
    # плюс кнопка политики.
    assert len(keyboard.inline_keyboard) == 2


def test_members_long_name_truncated_in_button_only() -> None:
    long_name = "И" * 100
    members = [_member(1001, "Иван", is_owner=True), _member(1002, long_name)]

    text, keyboard = format_members(members, "owner_only")

    # В тексте имя целиком, в подписи кнопки — обрезано.
    assert long_name in text
    button_label = keyboard.inline_keyboard[0][0].text
    assert button_label.endswith("…")
    assert len(button_label) <= MEMBER_NAME_BUTTON_LIMIT + 3


# --- расписание ---


def _slot(entry_id: int, weekday: int, subject: str) -> dict:
    """Один слот расписания в форме ответа `ScheduleEntryOut`."""
    return {"id": entry_id, "weekday": weekday, "subject": subject}


def test_schedule_groups_entries_by_weekday() -> None:
    entries = [
        _slot(1, 0, "Математика"),
        _slot(2, 2, "Физика"),
        _slot(3, 0, "Химия"),
    ]

    text, keyboard = format_schedule(entries, is_owner=False)

    assert "<b>Понедельник</b>" in text
    assert "<b>Среда</b>" in text
    assert "• Математика" in text
    assert "• Химия" in text
    # День-заголовок идёт перед своими предметами, дни — по возрастанию номера.
    assert text.index("<b>Понедельник</b>") < text.index("• Математика")
    assert text.index("<b>Понедельник</b>") < text.index("<b>Среда</b>")
    # Участник только смотрит: кнопок нет.
    assert keyboard is None


def test_schedule_empty_text_and_no_keyboard_for_participant() -> None:
    text, keyboard = format_schedule([], is_owner=False)

    assert text == SCHEDULE_EMPTY_TEXT
    assert keyboard is None


def test_schedule_empty_for_owner_still_has_add_button() -> None:
    text, keyboard = format_schedule([], is_owner=True)

    assert text == SCHEDULE_EMPTY_TEXT
    assert [row[0].text for row in keyboard.inline_keyboard] == [
        "➕ Добавить предмет"
    ]
    assert keyboard.inline_keyboard[-1][0].callback_data == "sched_add:start"


def test_schedule_owner_gets_delete_button_per_slot_and_add_button() -> None:
    entries = [_slot(7, 2, "Математика"), _slot(8, 4, "Английский язык")]

    _, keyboard = format_schedule(entries, is_owner=True)

    delete_buttons = [row[0] for row in keyboard.inline_keyboard[:-1]]
    assert [button.text for button in delete_buttons] == [
        "🗑 Ср: Математика",
        "🗑 Пт: Английский язык",
    ]
    assert [button.callback_data for button in delete_buttons] == [
        "sched_del:7",
        "sched_del:8",
    ]
    # Кнопка добавления — всегда последней строкой.
    assert keyboard.inline_keyboard[-1][0].callback_data == "sched_add:start"


def test_schedule_html_escaped_in_text_but_not_in_button() -> None:
    entries = [_slot(1, 0, "A&B <b>")]

    text, keyboard = format_schedule(entries, is_owner=True)

    assert "• A&amp;B &lt;b&gt;" in text
    # В подписи кнопки HTML не экранируем: Telegram не разбирает разметку в
    # тексте инлайн-кнопок.
    assert keyboard.inline_keyboard[0][0].text == "🗑 Пн: A&B <b>"


def test_schedule_long_subject_truncated_in_button_only() -> None:
    long_subject = "М" * 100

    text, keyboard = format_schedule([_slot(1, 0, long_subject)], is_owner=True)

    assert long_subject in text
    assert keyboard.inline_keyboard[0][0].text == (
        "🗑 Пн: " + "М" * SCHEDULE_SUBJECT_BUTTON_LIMIT + "…"
    )


def test_schedule_limit_truncates_and_shows_counter() -> None:
    entries = [_slot(index, index - 1, f"Предмет {index}") for index in range(1, 5)]

    text, keyboard = format_schedule(entries, is_owner=True, limit=2)

    assert "• Предмет 1" in text
    assert "• Предмет 2" in text
    assert "Предмет 3" not in text
    assert "Показаны первые 2 из 4" in text
    # Две кнопки удаления по показанным слотам плюс кнопка добавления.
    assert len(keyboard.inline_keyboard) == 3


def test_schedule_unknown_weekday_rendered_as_is() -> None:
    """Битые данные не роняют форматтер: день показываем как пришёл."""
    text, _ = format_schedule([_slot(1, 9, "Математика")], is_owner=False)

    assert "<b>9</b>" in text
    assert "• Математика" in text

