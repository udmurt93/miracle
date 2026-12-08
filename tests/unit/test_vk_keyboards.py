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
        keyboards.BTN_ADD_HOMEWORK,
        keyboards.BTN_SCHEDULE,
        keyboards.BTN_SEARCH,
        keyboards.BTN_GROUP,
        keyboards.BTN_NOTIFICATIONS,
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


def test_group_screen_keyboard_owner_has_settings():
    owner_commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(keyboards.group_screen_keyboard(True))
    ]
    member_commands = [
        json.loads(button["action"]["payload"])["command"]
        for button in _buttons(keyboards.group_screen_keyboard(False))
    ]

    assert "group:settings" in owner_commands
    assert "group:settings" not in member_commands
    assert "group:qr" in owner_commands
    assert "group:leave" in owner_commands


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
    assert len(_buttons(markup)) == keyboards.MAX_MEMBER_BUTTONS + 2


def test_vk_invite_link_requires_app_id_and_code():
    assert (
        keyboards.vk_invite_link(777, "ABC123")
        == "https://vk.com/app777#join_ABC123"
    )
    assert keyboards.vk_invite_link(None, "ABC123") == ""
    assert keyboards.vk_invite_link(777, "") == ""
