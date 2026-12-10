"""Юнит-тесты JSON-клавиатур VK-бота (Шаг 27.3)."""

from __future__ import annotations

import json

from vk_bot import keyboards


def _buttons(markup: dict) -> list[dict]:
    return [button for row in markup["buttons"] for button in row]


def test_main_keyboard_has_sections_and_no_app_without_id():
    markup = keyboards.main_keyboard()

    actions = [button["action"] for button in _buttons(markup)]
    assert markup["one_time"] is False
    assert markup["inline"] is False
    labels = [action["label"] for action in actions]
    assert labels == [
        keyboards.BTN_HOMEWORK,
        keyboards.BTN_SCHEDULE,
        keyboards.BTN_SEARCH,
        keyboards.BTN_GROUP,
    ]
    assert all(action["type"] == "text" for action in actions)


def test_main_keyboard_adds_open_app_when_app_id_given():
    markup = keyboards.main_keyboard(vk_app_id=777)
    app_buttons = [
        button["action"]
        for button in _buttons(markup)
        if button["action"]["type"] == "open_app"
    ]

    assert app_buttons == [
        {"type": "open_app", "label": keyboards.BTN_APP, "app_id": 777}
    ]


def test_callback_button_payload_is_json_with_command():
    button = keyboards.callback_button("QR", "group:qr")
    payload = json.loads(button["action"]["payload"])

    assert button["action"]["type"] == "callback"
    assert payload == {"command": "group:qr"}


def test_onboarding_and_cancel_keyboards_are_inline():
    assert keyboards.onboarding_keyboard()["inline"] is True
    assert keyboards.cancel_keyboard()["inline"] is True
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(keyboards.onboarding_keyboard())
    ]
    assert commands == ["onboarding:create", "onboarding:join"]


def test_onboarding_create_and_join_keyboards_fit_limits():
    create = keyboards.onboarding_create_keyboard()
    join = keyboards.onboarding_join_keyboard()

    assert create["inline"] is True
    assert join["inline"] is True
    _assert_inline_limits(create)
    _assert_inline_limits(join)

    assert [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(create)
    ] == ["onboarding:create:confirm", "onboarding:create:cancel"]
    assert [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(join)
    ] == ["onboarding:join:cancel"]

    # Подписи кнопок совпадают с каноническими из bot_shared.labels.
    assert [button["action"]["label"] for button in _buttons(create)] == [
        "Создать группу",
        "❌ Отмена",
    ]
    assert [button["action"]["label"] for button in _buttons(join)] == [
        "❌ Отмена"
    ]



def test_group_screen_keyboard_owner_has_settings():
    owner_commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(keyboards.group_screen_keyboard(True))
    ]
    member_commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(keyboards.group_screen_keyboard(False))
    ]

    assert "group:members" in owner_commands
    assert "group:members" in member_commands
    assert "group:settings" in owner_commands
    assert "group:settings" not in member_commands
    # Выход владельца — только из настроек, у участника — прямо в карточке.
    assert "group:leave" not in owner_commands
    assert "group:leave" in member_commands
    assert "group:qr" in owner_commands
    assert "group:regen" not in owner_commands


def test_settings_keyboard_encodes_target_platform():
    members = [
        {"vk_user_id": 10, "first_name": "Ваня", "is_owner": True, "can_post": True},
        {"vk_user_id": 11, "first_name": "Петя", "is_owner": False, "can_post": False},
        {"telegram_user_id": 12, "first_name": "Гоша", "is_owner": False, "can_post": True},
    ]
    markup = keyboards.settings_keyboard(members, keyboards.POLICY_OWNER_ONLY)
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]

    permissions = [p for p in payloads if p["command"] == "settings:perm"]
    assert [p["platform"] for p in permissions] == ["vk", "tg"]
    assert [p["user_id"] for p in permissions] == [11, 12]
    # Кнопка переключает текущее право: у Пети нет, у Гоши есть.
    assert [p["can_post"] for p in permissions] == [True, False]
    policy = next(p for p in payloads if p["command"] == "settings:policy")
    assert policy["policy"] == keyboards.POLICY_EVERYONE


def test_settings_keyboard_fits_vk_inline_limits():
    members = [
        {
            "vk_user_id": number,
            "first_name": f"Участник{number}",
            "is_owner": False,
            "can_post": False,
        }
        for number in range(1, 21)
    ]
    markup = keyboards.settings_keyboard(members, keyboards.POLICY_OWNER_ONLY)

    assert len(_buttons(markup)) <= keyboards.MAX_INLINE_BUTTONS
    assert len(markup["buttons"]) <= keyboards.MAX_INLINE_ROWS
    # 5 прав на страницу + политика + «▶» + выход/назад = 9 кнопок, 6 рядов.
    assert len(_buttons(markup)) == 9
    assert len(markup["buttons"]) == 6
    page_buttons = [
        json.loads(button["action"]["payload"])
        for button in _buttons(markup)
        if json.loads(button["action"]["payload"])["command"] == "group:settings"
    ]
    # На первой странице «◀» не нужна — остаётся только переход вперёд.
    assert {p["page"] for p in page_buttons} == {1}


def test_vk_invite_link_requires_app_id_and_code():
    assert (
        keyboards.vk_invite_link(777, "ABC123")
        == "https://vk.com/app777#join_ABC123"
    )
    assert keyboards.vk_invite_link(None, "ABC123") == ""
    assert keyboards.vk_invite_link(777, "") == ""


# --- Шаг 27.4: клавиатуры заданий, расписания и уведомлений ---


def _assert_inline_limits(markup: dict) -> None:
    assert markup["inline"] is True
    assert len(_buttons(markup)) <= keyboards.MAX_INLINE_BUTTONS
    assert len(markup["buttons"]) <= keyboards.MAX_INLINE_ROWS


def _homework_items(count: int) -> list[dict]:
    return [
        {
            "id": number,
            "subject": "Математика",
            "description": f"Задание {number}",
            "deadline": "2026-12-09",
            "completed": False,
            "can_edit": True,
            "is_personal": False,
            "attachments": [],
        }
        for number in range(1, count + 1)
    ]


def test_homework_list_keyboard_fits_limits_and_paginates():
    markup = keyboards.homework_list_keyboard(
        _homework_items(20), user_id=100, page=0
    )
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]

    _assert_inline_limits(markup)
    cards = [p for p in payloads if p["command"] == "hw:card"]
    assert len(cards) == keyboards.HOMEWORK_PAGE_SIZE
    assert cards[0]["page"] == 0
    assert any(p["command"] == "hw:list" and p.get("page") == 1 for p in payloads)


def test_homework_card_and_edit_keyboards_fit_limits():
    item = _homework_items(1)[0]
    item["attachments"] = [
        {"id": number, "file_type": "photo", "mime_type": "image/jpeg"}
        for number in range(1, 6)
    ]

    _assert_inline_limits(
        keyboards.homework_card_keyboard(item, user_id=100)
    )
    _assert_inline_limits(keyboards.homework_edit_keyboard(item))
    _assert_inline_limits(keyboards.homework_attachments_keyboard(item))
    _assert_inline_limits(
        keyboards.homework_deadline_keyboard(item, has_schedule_date=True)
    )
    _assert_inline_limits(keyboards.homework_edit_prompt_keyboard(1, "tok"))
    _assert_inline_limits(
        keyboards.homework_edit_clarification_keyboard(1, "tok")
    )
    _assert_inline_limits(
        keyboards.homework_edit_preview_keyboard(1, "tok", has_changes=True)
    )
    _assert_inline_limits(
        keyboards.homework_edit_preview_keyboard(1, "tok", has_changes=False)
    )
    _assert_inline_limits(keyboards.homework_edit_manual_keyboard(1, "tok"))


def test_homework_list_has_add_button_and_no_item_actions():
    """«➕ Добавить» есть, а действий над заданием в списке нет."""
    markup = keyboards.homework_list_keyboard(_homework_items(4), user_id=100)

    _assert_inline_limits(markup)
    labels = [button["action"]["label"] for button in _buttons(markup)]
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]
    assert any("Добавить" in label for label in labels)
    assert any(payload["command"] == "homework.add.start" for payload in payloads)

    item_commands = {
        payload["command"]
        for payload in payloads
        if payload["command"] in {
            "hw:toggle",
            "hw:files",
            "homework.edit.start",
            "hw:delete",
        }
    }
    assert item_commands == set()
    assert sum(payload["command"] == "hw:card" for payload in payloads) == 4


def test_homework_draft_keyboard_uses_canonical_actions_and_limits():
    markup = keyboards.homework_draft_keyboard(
        is_duplicate=True, scope="group", can_toggle_scope=True
    )

    _assert_inline_limits(markup)
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(markup)
    ]
    labels = [button["action"]["label"] for button in _buttons(markup)]

    assert commands == [
        "homework.add.preview.scope",
        "homework.add.preview.duplicate.skip",
        "homework.add.preview.duplicate.force",
        "homework.add.preview.clarify",
        "homework.add.preview.cancel",
    ]
    assert "Не добавлять" in labels
    assert "Добавить всё равно" in labels


def test_homework_manual_keyboard_fits_limits_and_keeps_scope_toggle():
    markup = keyboards.homework_manual_keyboard(
        scope="personal", can_toggle_scope=True
    )

    _assert_inline_limits(markup)
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(markup)
    ]
    assert commands == [
        "homework.add.preview.scope",
        "homework.add.manual.subject",
        "homework.add.manual.description",
        "homework.add.manual.deadline",
        "homework.add.manual.deadline.none",
        "homework.add.preview.confirm",
        "homework.add.preview.cancel",
    ]


def test_homework_list_pagination_keeps_context_and_search_has_nav():
    items = _homework_items(10)

    markup = keyboards.homework_list_keyboard(
        items,
        user_id=100,
        page=1,
        include_archived=True,
        sort_by="subject",
        source="search",
        show_controls=False,
    )
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]

    _assert_inline_limits(markup)
    cards = [payload for payload in payloads if payload["command"] == "hw:card"]
    # 5 результатов на страницу; контекст возврата сохраняется.
    assert len(cards) == 5
    assert {card["page"] for card in cards} == {1}
    assert {card["archive"] for card in cards} == {1}
    assert {card["sort"] for card in cards} == {"subject"}
    assert {card["source"] for card in cards} == {"search"}

    labels = [button["action"]["label"] for button in _buttons(markup)]
    commands = [payload["command"] for payload in payloads]
    assert any("Новый запрос" in label for label in labels)
    assert "search:new" in commands
    assert "search:back" in commands
    # В поиске нет управления архивом/сортировкой.
    assert "hw:archive" not in commands
    assert "hw:sort" not in commands


def test_homework_card_keyboard_has_five_buttons_and_hides_actions():
    item = _homework_items(1)[0]
    item["attachments"] = [
        {"id": 1, "file_type": "photo", "mime_type": "image/jpeg"}
    ]

    markup = keyboards.homework_card_keyboard(item, user_id=100)
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]

    _assert_inline_limits(markup)
    assert len(_buttons(markup)) == 5
    assert [payload["command"] for payload in payloads] == [
        "hw:toggle",
        "hw:files",
        "homework.edit.start",
        "hw:delete",
        "hw:back",
    ]

    read_only_item = _homework_items(1)[0]
    read_only_item["can_edit"] = False
    read_only = keyboards.homework_card_keyboard(read_only_item, user_id=100)
    read_only_commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(read_only)
    ]
    assert "homework.edit.start" not in read_only_commands
    assert "hw:delete" not in read_only_commands
    assert "hw:files" in read_only_commands
    assert "hw:back" in read_only_commands


def test_homework_attachments_keyboard_fits_limits_with_five_files():
    item = _homework_items(1)[0]
    item["attachments"] = [
        {"id": number, "file_type": "photo", "mime_type": "image/jpeg"}
        for number in range(1, 6)
    ]

    markup = keyboards.homework_attachments_keyboard(item, from_card=True)

    _assert_inline_limits(markup)
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]
    assert sum(payload["command"] == "hw:files_del" for payload in payloads) == 5
    assert any(payload["command"] == "hw:files_add" for payload in payloads)
    assert any(payload["command"] == "hw:files_back" for payload in payloads)


def test_schedule_keyboards_fit_limits():
    _assert_inline_limits(keyboards.schedule_view_keyboard(active="today"))
    # Вкладки и область остаются доступны вместе со страницами пагинации.
    _assert_inline_limits(
        keyboards.schedule_view_keyboard(
            active="this_week", scope="personal", page=1, pages=3
        )
    )
    _assert_inline_limits(
        keyboards.schedule_empty_keyboard(
            active="today",
            scope="personal",
            has_group=True,
            has_personal=False,
        )
    )
    _assert_inline_limits(
        keyboards.schedule_settings_keyboard(
            has_group=True, has_personal=False, is_owner=True
        )
    )
    _assert_inline_limits(
        keyboards.schedule_manage_keyboard(
            "group", has_group=True, has_personal=False, schedule_mode="biweekly"
        )
    )
    _assert_inline_limits(
        keyboards.schedule_manage_keyboard(
            "personal", has_group=True, has_personal=False, schedule_mode="weekly"
        )
    )
    _assert_inline_limits(keyboards.schedule_weekdays_keyboard("personal"))
    many_entries = [
        {"id": number, "subject": f"Предмет {number}", "week_type": "every"}
        for number in range(1, 11)
    ]
    markup = keyboards.schedule_day_edit_keyboard(
        many_entries, scope="group", weekday=0
    )
    _assert_inline_limits(markup)
    delete_buttons = [
        json.loads(button["action"]["payload"])
        for button in _buttons(markup)
        if json.loads(button["action"]["payload"])["command"] == "sched:del"
    ]
    assert len(delete_buttons) == 5
    _assert_inline_limits(keyboards.schedule_add_cancel_keyboard())
    _assert_inline_limits(keyboards.schedule_parity_keyboard())
    _assert_inline_limits(keyboards.schedule_open_keyboard())
    _assert_inline_limits(keyboards.schedule_import_input_keyboard("group", True))
    _assert_inline_limits(keyboards.schedule_import_input_keyboard("personal", False))
    _assert_inline_limits(keyboards.schedule_import_replace_keyboard())
    _assert_inline_limits(keyboards.schedule_import_discard_keyboard())
    _assert_inline_limits(keyboards.schedule_draft_keyboard(has_existing=True))
    _assert_inline_limits(keyboards.schedule_draft_keyboard(has_existing=False))


def test_notification_keyboards_fit_limits():
    settings = {
        "enabled": True,
        "include_overdue": True,
        "days_before": [0, 1, 2, 3, 7],
        "notify_time": "19:00",
        "timezone_offset_minutes": 180,
    }

    _assert_inline_limits(keyboards.notification_settings_keyboard(settings))
    _assert_inline_limits(keyboards.notification_time_keyboard())
    _assert_inline_limits(keyboards.notification_timezone_keyboard(page=0))
    _assert_inline_limits(keyboards.notification_digest_keyboard())


def test_timezone_keyboard_paginates_all_offsets():
    markup = keyboards.notification_timezone_keyboard(page=0)
    payloads = [
        json.loads(button["action"]["payload"]) for button in _buttons(markup)
    ]
    offsets = [p["minutes"] for p in payloads if p["command"] == "notif:tz_set"]

    assert len(offsets) == keyboards.TIMEZONE_PAGE_SIZE
    assert offsets[0] == keyboards.NOTIFICATION_TIMEZONE_OFFSETS[0]
    assert any(p["command"] == "notif:tz" for p in payloads)


def test_format_timezone_label():
    assert keyboards.format_timezone_label(180) == "UTC+3 (МСК)"
    assert keyboards.format_timezone_label(330) == "UTC+5:30"
    assert keyboards.format_timezone_label(-60) == "UTC-1"
