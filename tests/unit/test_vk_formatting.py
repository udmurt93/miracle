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


def test_group_card_contains_name_code_policy_and_members():
    text = formatting.format_group_card(STATUS, MEMBERS, vk_app_id=777)

    assert "11А" in text
    assert "ABC1234" in text
    assert "https://vk.com/app777#join_ABC1234" in text
    assert "публикует только владелец" in text
    assert "Участники (2):" in text
    assert "1. Иван — 👑 владелец" in text
    assert "2. Пётр (@petr) — участник" in text
    assert "<b>" not in text and "<a " not in text


def test_group_card_without_name_uses_fallback():
    status = {**STATUS, "name": None}
    assert formatting.group_name(status) == formatting.GROUP_NAME_FALLBACK


def test_group_card_truncates_long_member_list():
    members = [{"vk_user_id": number} for number in range(1, 41)]
    text = formatting.format_group_card(STATUS, members, limit=5)

    assert text.count("VK #") == 5
    assert "Показаны первые 5 из 40" in text


def test_group_settings_shows_policy_and_permissions():
    text = formatting.format_group_settings(MEMBERS, "everyone")

    assert "публиковать могут все участники" in text
    assert "Новые участники сразу могут добавлять задания: да" in text


def test_group_settings_truncates_permission_list():
    members = [{"vk_user_id": number} for number in range(1, 21)]
    text = formatting.format_group_settings(members, "owner_only")

    assert text.count("VK #") == formatting.MAX_MEMBER_BUTTONS
    assert "Показаны первые 8 из 20" in text


def test_qr_caption_contains_code_and_vk_link():
    text = formatting.format_qr_caption(STATUS, vk_app_id=777)

    assert "ABC1234" in text
    assert "https://vk.com/app777#join_ABC1234" in text


def test_section_stub_mentions_next_update():
    text = formatting.section_stub("📋 Задания")

    assert "📋 Задания" in text
    assert "следующем обновлении" in text
