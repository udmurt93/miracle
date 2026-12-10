"""Паритет онбординга и ошибок TG/VK (Шаг 29.8).

Оба бота обязаны показывать одинаковый текст, одинаковый набор действий и
одинаково вести себя в пограничных случаях: нет группы, отмена создания,
неверный код, 5xx бэкенда. Проверки идут через общий стенд
`tests/parity/harness.py`.
"""

from __future__ import annotations

import pytest

from bot_shared import texts
from bot_shared.actions import ActionID
from tests.parity.harness import actions_of, contains, screen_with

ONBOARDING_ACTIONS = {
    ActionID.ONBOARDING_CREATE,
    ActionID.ONBOARDING_JOIN,
}
CREATE_CONFIRM_ACTIONS = {
    ActionID.ONBOARDING_CREATE_CONFIRM,
    ActionID.ONBOARDING_CREATE_CANCEL,
}
JOIN_INPUT_ACTIONS = {ActionID.ONBOARDING_JOIN_CANCEL}


def _is_main_menu_button(label: str) -> bool:
    return label in {"📋 Задания", "📅 Расписание", "🔍 Поиск", "👥 Группа"}


@pytest.mark.anyio
async def test_start_without_group_same_onboarding(tg, vk, backend):
    backend.group = None

    tg_screens = await tg.message("/start")
    vk_screens = await vk.message("/start")

    tg_screen = screen_with(tg_screens, texts.ONBOARDING_START_TEXT)
    vk_screen = screen_with(vk_screens, texts.ONBOARDING_START_TEXT)
    assert tg_screen.lines == vk_screen.lines

    assert actions_of(tg_screens) == ONBOARDING_ACTIONS
    assert actions_of(vk_screens) == ONBOARDING_ACTIONS

    # Онбординг показывается без нижнего меню разделов.
    for screens in (tg_screens, vk_screens):
        labels = [button for screen in screens for button in screen.buttons]
        assert not [label for label in labels if _is_main_menu_button(label)]


@pytest.mark.anyio
async def test_create_group_requires_same_confirmation(tg, vk, backend):
    backend.group = None
    await tg.message("/start")
    await vk.message("/start")

    tg_screens = await tg.callback("onboarding:create")
    vk_screens = await vk.callback("onboarding:create")

    tg_screen = screen_with(tg_screens, texts.ONBOARDING_CREATE_CONFIRM_TEXT)
    vk_screen = screen_with(vk_screens, texts.ONBOARDING_CREATE_CONFIRM_TEXT)
    assert tg_screen.lines == vk_screen.lines

    assert actions_of(tg_screens) == CREATE_CONFIRM_ACTIONS
    assert actions_of(vk_screens) == CREATE_CONFIRM_ACTIONS

    # До подтверждения группа не создаётся.
    assert not [
        call for name, call in backend.calls if name == "create_group"
    ]


@pytest.mark.anyio
async def test_create_cancel_returns_to_same_onboarding(tg, vk, backend):
    backend.group = None
    await tg.message("/start")
    await vk.message("/start")

    await tg.callback("onboarding:create")
    await vk.callback("onboarding:create")

    tg_screens = await tg.callback("onboarding:create:cancel")
    vk_screens = await vk.callback("onboarding:create:cancel")

    tg_screen = screen_with(tg_screens, texts.ONBOARDING_START_TEXT)
    vk_screen = screen_with(vk_screens, texts.ONBOARDING_START_TEXT)
    assert tg_screen.lines == vk_screen.lines
    assert actions_of(tg_screens) == ONBOARDING_ACTIONS
    assert actions_of(vk_screens) == ONBOARDING_ACTIONS


@pytest.mark.anyio
async def test_invalid_invite_code_same_error_and_state(tg, vk, backend):
    backend.group = None
    backend.fail("join_group", 404)

    await tg.message("/start")
    await vk.message("/start")
    await tg.callback("onboarding:join")
    await vk.callback("onboarding:join")

    tg_screens = await tg.message("wrong")
    vk_screens = await vk.message("wrong")

    tg_screen = screen_with(tg_screens, texts.INVALID_INVITE_CODE_TEXT)
    vk_screen = screen_with(vk_screens, texts.INVALID_INVITE_CODE_TEXT)
    assert tg_screen.lines == vk_screen.lines
    assert actions_of(tg_screens) == JOIN_INPUT_ACTIONS
    assert actions_of(vk_screens) == JOIN_INPUT_ACTIONS

    # Ошибка не сбрасывает ввод: следующий код уходит в join_group.
    backend.failures.pop("join_group")
    await tg.message("abc1234")
    await vk.message("abc1234")

    joins = [
        call for name, call in backend.calls if name == "join_group"
    ]
    assert [call["invite_code"] for call in joins] == [
        "WRONG",
        "WRONG",
        "ABC1234",
        "ABC1234",
    ]
    assert {call["platform"] for call in joins} == {"telegram", "vk"}


@pytest.mark.anyio
async def test_backend_5xx_same_service_text_not_no_group(tg, vk, backend):
    backend.fail("list_homework", 503)

    tg_screens = await tg.message("/list")
    vk_screens = await vk.message("/list")

    tg_screen = screen_with(tg_screens, texts.SERVICE_UNAVAILABLE_TEXT)
    vk_screen = screen_with(vk_screens, texts.SERVICE_UNAVAILABLE_TEXT)
    assert tg_screen.lines == vk_screen.lines

    for screens in (tg_screens, vk_screens):
        assert texts.NOT_IN_GROUP_TEXT not in " ".join(
            screen.plain for screen in screens
        )


@pytest.mark.anyio
async def test_no_group_400_same_onboarding_text(tg, vk, backend):
    backend.fail("list_homework", 400)

    tg_screens = await tg.message("/list")
    vk_screens = await vk.message("/list")

    tg_screen = screen_with(tg_screens, texts.NOT_IN_GROUP_TEXT)
    vk_screen = screen_with(vk_screens, texts.NOT_IN_GROUP_TEXT)
    assert tg_screen.lines == vk_screen.lines
    assert actions_of(tg_screens) == ONBOARDING_ACTIONS
    assert actions_of(vk_screens) == ONBOARDING_ACTIONS


@pytest.mark.anyio
async def test_old_onboarding_callbacks_work_in_both(tg, vk, backend):
    backend.group = None
    await tg.message("/start")
    await vk.message("/start")

    # Старые callback'и остаются алиасами: join открывает ввод кода.
    tg_join = await tg.callback("onboarding:join")
    vk_join = await vk.callback("onboarding:join")
    assert tg_join[-1].lines == vk_join[-1].lines
    contains(tg_join[-1], texts.ONBOARDING_JOIN_PROMPT_TEXT)

    # Старый `cancel` из ввода кода возвращает онбординг.
    tg_cancel = await tg.callback("cancel")
    vk_cancel = await vk.callback("cancel")
    assert tg_cancel[-1].lines == vk_cancel[-1].lines
    contains(tg_cancel[-1], texts.ONBOARDING_START_TEXT)
