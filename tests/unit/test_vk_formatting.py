"""Юнит-тесты plain-text сообщений VK-бота (Шаг 27.3).

ВК не рендерит HTML, поэтому проверяем, что в текстах нет разметки и что
данные бэкенда попадают в сообщение в понятном виде.
"""

from __future__ import annotations

from vk_bot import formatting

STATUS = {
    "id": 1,
    "name": "11А",
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}

MEMBERS = [
    {
        "telegram_user_id": 3002,
        "full_name": "Иван",
        "first_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "vk_user_id": 2002,
        "first_name": "Пётр",
        "username": "petr",
        "is_owner": False,
        "can_post": False,
    },
]


def test_to_plain_text_strips_telegram_markup_but_keeps_math():
    assert (
        formatting.to_plain_text("📅 <b>Эта неделя</b> &amp; 5 < 6 > 3")
        == "📅 Эта неделя & 5 < 6 > 3"
    )
    # Экранированные и самозакрывающиеся теги тоже не должны доходить до VK.
    assert formatting.to_plain_text("A &lt;b&gt;B&lt;/b&gt;") == "A B"
    assert formatting.to_plain_text("<b/>Текст</b>") == "Текст"


def test_member_name_prefers_first_name_and_username():
    assert formatting.member_name(MEMBERS[0]) == "Иван"
    assert formatting.member_name(MEMBERS[1]) == "Пётр (@petr)"


def test_member_name_falls_back_to_platform_id():
    assert (
        formatting.member_name({"telegram_user_id": 5}) == "TG #5"
    )
    assert formatting.member_name({"vk_user_id": 6}) == "VK #6"
    assert formatting.member_name({}) == "Участник"


def test_member_role():
    assert formatting.member_role(MEMBERS[0]) == formatting.ROLE_OWNER
    assert formatting.member_role({"can_post": True}) == formatting.ROLE_CAN_POST
    assert formatting.member_role({}) == formatting.ROLE_MEMBER


def test_group_card_contains_code_policy_and_member_count():
    text = formatting.format_group_card(STATUS, MEMBERS, vk_group_id=555)

    assert text.startswith("👥 Группа")
    assert "Название: 11А" in text
    assert "Ваша роль: владелец" in text
    assert "Участников: 2" in text
    assert "ABC1234" in text
    assert "https://vk.com/write-555?ref=join_ABC1234" in text
    assert "Права на ДЗ: ДЗ ведёт только владелец" in text
    # Состав — на отдельном экране group.members.
    assert "Иван" not in text
    assert "<b>" not in text and "<a " not in text


def test_group_status_has_no_members_or_name():
    text = formatting.format_group_status(STATUS, vk_group_id=555)

    assert text.startswith("Ваша группа")
    assert "11А" not in text
    assert "ABC1234" in text
    assert "https://vk.com/write-555?ref=join_ABC1234" in text
    assert "Участники" not in text


def test_group_status_prefers_backend_vk_link():
    text = formatting.format_group_status(
        {
            **STATUS,
            "vk_invite_link": "https://vk.com/write-9?ref=join_ABC1234",
        },
        vk_group_id=555,
    )

    assert "https://vk.com/write-9?ref=join_ABC1234" in text
    assert "https://vk.com/write-555" not in text


def test_members_screen_shows_roles_and_pagination():
    text, page, pages = formatting.format_members_screen(MEMBERS)

    assert "Участники группы" in text
    assert "1. Иван — 👑 владелец" in text
    assert "2. Пётр (@petr) — 👀 только чтение" in text
    assert page == 0
    assert pages == 1
    assert "Права" not in text


def test_members_screen_shows_typical_group_on_one_page():
    members = [
        {"vk_user_id": number, "first_name": f"Участник{number}"}
        for number in range(1, 13)
    ]

    text, page, pages = formatting.format_members_screen(members)

    assert page == 0
    assert pages == 1
    assert "Участник12" in text
    assert "Страница" not in text


def test_group_card_without_name_uses_fallback():
    status = {**STATUS, "name": None}
    assert formatting.group_name(status) == formatting.GROUP_NAME_FALLBACK


def test_group_card_shows_member_count_without_list():
    members = [{"vk_user_id": number} for number in range(1, 41)]
    text = formatting.format_group_card(STATUS, members)

    assert "Участников: 40" in text
    assert "VK #" not in text


def test_group_settings_shows_policy_and_permissions():
    text, page, pages = formatting.format_group_settings(MEMBERS, "everyone")

    assert "Ведут ДЗ группы: 1 из 2" in text
    assert "Новые участники: ✏️ ведут ДЗ группы" in text
    assert "Передача владения" in text
    assert page == 0
    assert pages == 1


def test_group_settings_owner_only_counts_and_pages():
    members = [{"vk_user_id": number} for number in range(1, 21)]
    text, page, pages = formatting.format_group_settings(members, "owner_only")

    assert "Ведут ДЗ группы: 0 из 20" in text
    assert "Новые участники: 👀 только чтение" in text
    assert "VK #" not in text
    assert page == 0
    assert pages == 1


def test_qr_caption_contains_code_and_vk_link():
    text = formatting.format_qr_caption(STATUS, vk_group_id=555)

    assert "ABC1234" in text
    assert "https://vk.com/write-555?ref=join_ABC1234" in text


def test_help_text_lists_ready_sections_without_stale_promises():
    text = formatting.HELP_TEXT

    assert "Miracle" in text
    assert "📋 Задания" in text
    assert "📅 Расписание" in text
    assert "следующем обновлении" not in text


# --- Шаг 27.4: задания, расписание и уведомления ---


def _item(**extra) -> dict:
    base = {
        "id": 1,
        "subject": "Математика",
        "description": "Решить №5",
        "deadline": "2026-12-09",
        "deadline_from_schedule": False,
        "completed": False,
        "is_personal": False,
        "attachments": [],
    }
    base.update(extra)
    return base


def test_homework_list_and_card_are_plain_text():
    text = formatting.format_homework_list([_item()], user_id=100)

    assert "Математика" in text
    assert "Решить №5" in text
    assert "до 09.12" in text
    assert "<b>" not in text and "<i>" not in text


def test_homework_list_with_five_items_fits_one_page():
    items = [
        _item(id=number, description=f"Задание {number}")
        for number in range(1, 6)
    ]

    text = formatting.format_homework_list(items, user_id=100)

    assert "Задание 5" in text
    assert "Страница" not in text


def test_homework_card_marks_completed_and_attachments():
    item = _item(
        completed=True,
        attachments=[
            {
                "id": 5,
                "file_type": "photo",
                "mime_type": "image/jpeg",
                "file_size": 2048,
            }
        ],
    )
    text = formatting.format_homework_card(item, user_id=100)

    assert "✅ выполнено" in text
    assert "Вложения (1):" in text
    assert "1. фото" in text
    assert "2 КБ" in text


def test_is_homework_completed_supports_legacy_completed_by():
    assert formatting.is_homework_completed({"completed": True}, 1) is True
    assert formatting.is_homework_completed(
        {"completed_by": [7]}, 7
    ) is True
    assert formatting.is_homework_completed({"completed_by": [7]}, 8) is False


def test_parse_deadline_input_accepts_common_formats():
    from datetime import date

    reference = date(2026, 12, 8)
    assert formatting.parse_deadline_input("15.12.2027", reference) == date(2026, 12, 15).replace(year=2027)
    assert formatting.parse_deadline_input("15.12", reference) == date(2026, 12, 15)
    assert formatting.parse_deadline_input("2027-01-05", reference) == date(2027, 1, 5)
    assert formatting.parse_deadline_input("мусор", reference) is None


def test_schedule_day_and_week_show_lesson_details():
    entries = [
        {
            "weekday": 0,
            "subject": "Физика",
            "lesson_number": 2,
            "lesson_time": "10:00",
            "room": "204",
            "teacher": "Иванов",
            "week_type": "odd",
        }
    ]
    from datetime import date

    day_text, day_pages = formatting.format_schedule_day(
        entries,
        date(2026, 12, 7),
        schedule_mode="biweekly",
        current_week_parity="odd",
        today=date(2026, 12, 7),
    )
    week_text, week_pages = formatting.format_schedule_week(
        entries,
        date(2026, 12, 7),
        schedule_mode="biweekly",
        current_week_parity="odd",
        today=date(2026, 12, 7),
    )

    assert day_pages == 1
    assert week_pages == 1
    for text in (day_text, week_text):
        assert "Физика" in text
        assert "10:00" in text
        assert "каб. 204" in text
        assert "Иванов" in text
        assert "нечётная" in text


def test_schedule_draft_preview_lists_slots_and_new_subjects():
    draft = {
        "slots": [
            {"weekday": 0, "subject": "Физика", "week_type": "every"},
            {"weekday": 1, "subject": "Химия", "week_type": "even"},
        ],
        "new_subjects": ["Химия"],
    }
    text = formatting.format_schedule_draft(draft, "group")

    assert "Распознано пар: 2" in text
    assert "Физика" in text
    assert "Химия (чётная)" in text
    assert "Новые предметы: Химия" in text


def test_notification_settings_and_digest_are_plain_text():
    settings = {
        "enabled": True,
        "include_overdue": True,
        "lead_days": 2,
        "notify_time": "19:00",
        "timezone_offset_minutes": 180,
        "timezone_is_manual": True,
    }
    digest = {
        "overdue": [
            {
                "id": 1,
                "subject": "Химия",
                "description": "Отчёт",
                "deadline": "2026-12-01",
                "is_personal": True,
                "attachments_count": 0,
            }
        ],
        "upcoming": [
            {
                "days_before": 1,
                "target_date": "2026-12-09",
                "items": [
                    {
                        "id": 2,
                        "subject": "Математика",
                        "description": "№5",
                        "deadline": "2026-12-09",
                        "is_personal": False,
                        "attachments_count": 1,
                    }
                ],
            }
        ],
    }
    settings_text = formatting.format_notification_settings(settings)
    digest_text = formatting.format_notification_digest(digest)

    assert "19:00" in settings_text
    assert "UTC+3 (МСК)" in settings_text
    assert "каждый день за 2 дня до сдачи" in settings_text
    assert "<b>" not in settings_text
    assert "Просрочено:" in digest_text
    assert "На завтра (09.12.2026):" in digest_text
    assert "👤" in digest_text
    assert "<b>" not in digest_text


def test_split_text_respects_limit():
    text = "строка\n" * 1000

    parts = formatting.split_text(text, limit=100)

    assert len(parts) > 1
    assert all(len(part) <= 100 for part in parts)
    assert "".join(part + "\n" for part in parts).count("строка") >= 1000


def _manual_draft(**overrides):
    draft = {
        "subject": "Математика",
        "description": "№5, стр. 12",
        "deadline": "2026-10-05",
    }
    draft.update(overrides)
    return draft


def test_manual_draft_text_matches_telegram_fields():
    text = formatting.format_homework_manual_draft(_manual_draft())

    assert "Не удалось распознать задание. Заполните поля вручную." in text
    assert "Предмет: Математика" in text
    assert "Задание: №5, стр. 12" in text
    assert "Срок: 05.10" in text
    assert "<b>" not in text


def test_manual_draft_placeholders_and_attachments():
    text = formatting.format_homework_manual_draft(
        _manual_draft(subject=None, description="", deadline=None),
        attachments_count=2,
    )

    assert "Предмет: не указан" in text
    assert "Задание: не заполнено" in text
    assert "Срок: не указан" in text
    assert "Вложения: 2 шт." in text


def test_manual_draft_personal_scope_without_toggle():
    text = formatting.format_homework_manual_draft(
        _manual_draft(), scope="personal", can_toggle_scope=False
    )

    assert "личное задание (видно только вам)" in text.casefold()


# --- LLM-правка существующего ДЗ (Шаг 29.6b) ---


def test_edit_preview_plain_text_matches_contract():
    text = formatting.format_homework_edit_preview(
        {
            "homework_id": 7,
            "has_changes": True,
            "fields": [
                {"field": "subject", "before": "Математика", "after": "Физика"},
                {"field": "description", "before": "№5", "after": "№6"},
                {"field": "deadline", "before": "2026-12-15", "after": None},
            ],
        }
    )

    assert text.startswith("✏️ Предпросмотр изменений")
    assert "📚 Предмет: Математика → Физика" in text
    assert "📝 Описание: №5 → №6" in text
    assert "📅 Срок: 15.12 → без срока" in text


def test_edit_preview_no_changes_and_schedule_flag():
    text = formatting.format_homework_edit_preview(
        {"homework_id": 7, "has_changes": False, "fields": []}
    )
    assert "Изменений нет." in text

    schedule_text = formatting.format_homework_edit_preview(
        {
            "homework_id": 7,
            "has_changes": True,
            "fields": [
                {
                    "field": "deadline_from_schedule",
                    "before": False,
                    "after": True,
                }
            ],
        }
    )
    assert "📅 Срок: по расписанию" in schedule_text


def test_edit_prompt_and_manual_fallback_texts():
    assert formatting.format_homework_edit_prompt().startswith(
        "Напишите, что изменить"
    )
    assert formatting.format_homework_edit_manual_fallback({"id": 7}) == (
        "Не удалось распознать правку. Измените поля вручную."
    )
