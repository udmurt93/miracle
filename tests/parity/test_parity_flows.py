"""Smoke-сценарии паритета TG и VK (Шаг 28.1).

Один сценарий прогоняется через оба бота на общей заглушке бэкенда:

- зелёные тесты проверяют контракт: одинаковые факты, одинаковые логические
  действия и одинаковый текст экранов;
- `xfail(strict=True)` фиксировал известные расхождения VK с эталоном TG;
  на Шаге 28.7 реестр расхождений пуст, маркеров в тестах нет
  (реестр: `docs/BOT_PARITY.md`).

Стенд не требует `.env`, БД, сети, реального Telegram/VK и LLM.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from bot_shared.actions import ActionID
from tests.parity.harness import (
    DEADLINE,
    TODAY,
    Screen,
    actions_of,
    contains,
    has_actions,
    screen_with,
)
from tests.unit.conftest import photo_sizes

DEADLINE_LABEL = DEADLINE.strftime("%d.%m")

SECTIONS = {"📋 Задания", "📅 Расписание", "🔍 Поиск", "👥 Группа"}
DONE_ITEM_ACTIONS = {
    ActionID.HOMEWORK_TOGGLE,
    ActionID.HOMEWORK_FILES,
    ActionID.HOMEWORK_EDIT_START,
    ActionID.HOMEWORK_DELETE_START,
}
DRAFT_ACTIONS = {
    ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM,
    ActionID.HOMEWORK_ADD_PREVIEW_CLARIFY,
    ActionID.HOMEWORK_ADD_PREVIEW_CANCEL,
}
# У дубликата вместо «Подтвердить» — «Добавить всё равно»: отдельный Action ID.
DRAFT_DUPLICATE_ACTIONS = (
    DRAFT_ACTIONS - {ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM}
) | {
    ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_FORCE,
    ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_SKIP,
}


def _vk_photo(url: str = "https://example.test/homework.jpg") -> dict:
    return {
        "attachments": [
            {
                "type": "photo",
                "photo": {
                    "id": 7,
                    "sizes": [
                        {
                            "url": url,
                            "width": 1280,
                            "height": 720,
                            "file_size": 1024,
                        }
                    ],
                },
            }
        ]
    }


def _last(screens: list[Screen]) -> Screen:
    assert screens, "бот ничего не отправил"
    return screens[-1]


def _menu_blocks(screens: list[Screen]) -> set[str]:
    return {button for screen in screens for button in screen.buttons} & SECTIONS


# --- 1. /start --------------------------------------------------------------


@pytest.mark.anyio
async def test_start_shows_same_group_facts(tg, vk, backend):
    tg_screens = await tg.message("/start")
    vk_screens = await vk.message("/start")

    tg_group = screen_with(tg_screens, "ABC123")
    vk_group = screen_with(vk_screens, "ABC123")
    for screen in (tg_group, vk_group):
        contains(
            screen,
            "ABC123",
            "владелец",
            "публиковать могут все участники",
        )

    has_actions(
        tg_screens,
        {
            ActionID.MENU_HOMEWORK,
            ActionID.MENU_SCHEDULE,
            ActionID.MENU_SEARCH,
            ActionID.MENU_GROUP,
        },
    )
    has_actions(
        vk_screens,
        {
            ActionID.MENU_HOMEWORK,
            ActionID.MENU_SCHEDULE,
            ActionID.MENU_SEARCH,
            ActionID.MENU_GROUP,
        },
    )


@pytest.mark.anyio
async def test_start_screen_text_identical(tg, vk, backend):
    tg_group = screen_with(await tg.message("/start"), "ABC123")
    vk_group = screen_with(await vk.message("/start"), "ABC123")

    assert tg_group.lines == vk_group.lines


# --- 2. Главное меню --------------------------------------------------------


@pytest.mark.anyio
async def test_main_menu_sections_open_same_section(tg, vk, backend):
    tg_start = await tg.message("/start")
    vk_start = await vk.message("/start")

    assert _menu_blocks(tg_start) == SECTIONS
    assert _menu_blocks(vk_start) == SECTIONS

    # Нажатие пункта меню ведёт в один и тот же раздел — список заданий.
    tg_list = _last(await tg.message("📋 Задания"))
    vk_list = _last(await vk.message("📋 Задания"))
    for screen in (tg_list, vk_list):
        contains(screen, "математика", "параграф 12", "физика")


@pytest.mark.anyio
async def test_main_menu_buttons_identical(tg, vk, backend):
    tg_buttons = {b for s in await tg.message("/start") for b in s.buttons}
    vk_buttons = {b for s in await vk.message("/start") for b in s.buttons}

    assert tg_buttons == vk_buttons
    assert tg_buttons == SECTIONS


# --- 3. Карточка группы и участники -----------------------------------------

GROUP_SCREEN_ACTIONS = {
    ActionID.GROUP_MEMBERS_OPEN,
    ActionID.GROUP_QR,
    ActionID.GROUP_NOTIFICATIONS_OPEN,
    ActionID.GROUP_SETTINGS_OPEN,
}


@pytest.mark.anyio
async def test_group_screen_facts_identical(tg, vk, backend):
    tg_group = screen_with(await tg.message("/group"), "ABC123")
    vk_group = screen_with(await vk.message("/group"), "ABC123")

    assert tg_group.lines == vk_group.lines
    for screen in (tg_group, vk_group):
        contains(
            screen,
            "Название: 11А",
            "Ваша роль: владелец",
            "Участников: 2",
            "Код приглашения: ABC123",
            "публиковать могут все участники",
        )
        # Состав живёт на отдельном экране group.members.
        assert "Иван — 👑 владелец" not in screen.plain


@pytest.mark.anyio
async def test_group_screen_exposes_same_actions(tg, vk, backend):
    tg_screens = await tg.message("/group")
    vk_screens = await vk.message("/group")

    assert actions_of(tg_screens) == GROUP_SCREEN_ACTIONS
    assert actions_of(vk_screens) == GROUP_SCREEN_ACTIONS


@pytest.mark.anyio
async def test_members_screen_text_identical(tg, vk, backend):
    tg_members = _last(await tg.message("/members"))
    vk_members = _last(await vk.message("/members"))

    assert tg_members.lines == vk_members.lines
    for screen in (tg_members, vk_members):
        contains(
            screen,
            "Участники группы",
            "1. Иван — 👑 владелец",
            "2. Мария — ✏️ может добавлять ДЗ",
        )


@pytest.mark.anyio
async def test_members_screen_exposes_same_actions(tg, vk, backend):
    tg_screens = await tg.message("/members")
    vk_screens = await vk.message("/members")

    assert actions_of(tg_screens) == {ActionID.NAV_BACK}
    assert actions_of(vk_screens) == {ActionID.NAV_BACK}


@pytest.mark.anyio
async def test_members_screen_open_to_every_member(tg, vk, backend):
    backend.group["is_owner"] = False
    backend.group["can_post"] = False

    tg_members = _last(await tg.message("/members"))
    vk_members = _last(await vk.message("/members"))

    assert tg_members.lines == vk_members.lines
    for screen in (tg_members, vk_members):
        contains(screen, "Участники группы", "1. Иван — 👑 владелец")
        assert "только для владельца" not in screen.plain.lower()


@pytest.mark.anyio
async def test_group_settings_owner_only_identical(tg, vk, backend):
    tg_screens = await tg.callback("grp:settings")
    vk_screens = await vk.callback("group:settings")

    assert tg_screens[-1].lines == vk_screens[-1].lines
    contains(tg_screens[-1], "Настройки группы", "Права участников")

    backend.group["is_owner"] = False
    tg_denied = await tg.callback("grp:settings")
    vk_denied = await vk.callback("group:settings")
    assert tg_denied == []
    assert vk_denied == []
    assert "владельцу" in _tg_toast(tg)
    assert "владельцу" in _vk_toast(vk)


def _tg_toast(tg) -> str:
    assert tg.session.answered, "TG не ответил на callback"
    return tg.session.answered[-1]["text"] or ""


def _vk_toast(vk) -> str:
    assert vk.result is not None, "VK не вернул ответ на callback"
    return vk.result.get("text") or ""


@pytest.mark.anyio
async def test_outside_group_has_no_group_controls(tg, vk, backend):
    backend.group = None

    for transport in (tg, vk):
        screens = await transport.message("/group")
        assert actions_of(screens) & GROUP_SCREEN_ACTIONS == set()
        _last(screens)  # бот что-то показал вместо пустоты
        assert all("QR" not in button for screen in screens for button in screen.buttons)


@pytest.mark.anyio
async def test_granting_permission_notifies_member(vk, backend):
    backend.members[1]["can_post"] = False

    screens = await vk.callback(
        "members:perm", platform="vk", user_id=101, can_post=True
    )

    assert any(
        screen.plain == "Владелец разрешил вам добавлять задания"
        for screen in screens
    )
    permission_calls = [
        kwargs for name, kwargs in backend.calls if name == "set_member_permission"
    ]
    assert permission_calls[-1]["can_post"] is True
    assert permission_calls[-1]["target_id"] == 101


# --- 5. Список ДЗ -----------------------------------------------------------


@pytest.mark.anyio
async def test_homework_list_shows_same_items(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    for screen in (tg_list, vk_list):
        contains(screen, "математика", "параграф 12, задачи 3-5", DEADLINE_LABEL)
        contains(screen, "физика", "лабораторная работа")
        assert ActionID.HOMEWORK_ARCHIVE_TOGGLE in screen.actions

    assert {ActionID.HOMEWORK_ARCHIVE_TOGGLE} <= tg_list.actions & vk_list.actions


@pytest.mark.anyio
async def test_homework_list_text_identical(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    assert tg_list.lines == vk_list.lines


@pytest.mark.anyio
async def test_homework_list_rows_open_card(tg, vk, backend):
    """Строка списка ведёт в карточку; действий над заданием в списке нет."""
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    assert ActionID.HOMEWORK_OPEN in tg_list.actions
    assert ActionID.HOMEWORK_OPEN in vk_list.actions
    not_in_list = {
        ActionID.HOMEWORK_TOGGLE,
        ActionID.HOMEWORK_FILES,
        ActionID.HOMEWORK_EDIT_START,
        ActionID.HOMEWORK_DELETE_START,
    }
    assert not (not_in_list & tg_list.actions)
    assert not (not_in_list & vk_list.actions)


@pytest.mark.anyio
async def test_homework_list_defaults_to_deadline_sort(tg, vk, backend):
    await tg.message("/list")
    await vk.message("/list")

    calls = [kwargs for name, kwargs in backend.calls if name == "list_homework"]
    tg_call = next(call for call in calls if call["platform"] == "telegram")
    vk_call = next(call for call in calls if call["platform"] == "vk")

    assert tg_call["sort_by"] == "deadline"
    assert vk_call["sort_by"] == "deadline"
    assert tg_call["include_archived"] is False
    assert vk_call["include_archived"] is False
    assert vk_call["scope"] is None


@pytest.mark.anyio
async def test_homework_archive_toggle_identical(tg, vk, backend):
    tg_list = _last(await tg.callback("list:archive:1:deadline"))
    vk_list = _last(
        await vk.callback("hw:archive", archive=1, sort="deadline", page=0)
    )

    assert tg_list.lines == vk_list.lines
    assert ActionID.HOMEWORK_ARCHIVE_TOGGLE in tg_list.actions
    assert ActionID.HOMEWORK_ARCHIVE_TOGGLE in vk_list.actions


@pytest.mark.anyio
async def test_homework_sort_toggle_identical(tg, vk, backend):
    tg_list = _last(await tg.callback("list:sort:subject:0"))
    vk_list = _last(
        await vk.callback("hw:sort", sort="subject", archive=0, page=0)
    )

    assert tg_list.lines == vk_list.lines
    assert ActionID.HOMEWORK_SORT_TOGGLE in tg_list.actions
    assert ActionID.HOMEWORK_SORT_TOGGLE in vk_list.actions
    assert any(
        call["sort_by"] == "subject"
        for name, call in backend.calls
        if name == "list_homework"
    )


@pytest.mark.anyio
async def test_homework_toggle_from_list_identical(tg, vk, backend):
    """Старые callback'и отметки в списке остаются рабочими алиасами."""
    tg_list = _last(await tg.callback("toggle:5"))
    backend.reset_items()
    vk_list = _last(
        await vk.callback(
            "hw:toggle", id=5, view="list", archive=0, sort="deadline", page=0
        )
    )

    assert tg_list.lines == vk_list.lines
    # Отметка сохраняется, но действие в списке больше не показывается.
    assert "✅" in tg_list.text
    assert ActionID.HOMEWORK_TOGGLE not in tg_list.actions
    assert ActionID.HOMEWORK_TOGGLE not in vk_list.actions


# --- 6. Карточка ДЗ ---------------------------------------------------------


@pytest.mark.anyio
async def test_homework_list_to_card_and_back_identical(tg, vk, backend):
    """Список → карточка → назад возвращает в тот же список."""
    tg_card = _last(await tg.callback("hw_card:5:1:subject:0:list"))
    vk_card = _last(
        await vk.callback(
            "hw:card", id=5, archive=1, sort="subject", page=0, source="list"
        )
    )

    assert tg_card.lines == vk_card.lines
    assert tg_card.actions == vk_card.actions
    assert DONE_ITEM_ACTIONS <= vk_card.actions

    tg_back = _last(await tg.callback("hw_back:1:subject:0:list"))
    vk_back = _last(
        await vk.callback(
            "hw:back", archive=1, sort="subject", page=0, source="list"
        )
    )

    assert tg_back.lines == vk_back.lines
    assert (
        ActionID.HOMEWORK_ARCHIVE_TOGGLE in tg_back.actions
        and ActionID.HOMEWORK_ARCHIVE_TOGGLE in vk_back.actions
    )
    assert (
        ActionID.HOMEWORK_SORT_TOGGLE in tg_back.actions
        and ActionID.HOMEWORK_SORT_TOGGLE in vk_back.actions
    )


@pytest.mark.anyio
async def test_homework_card_toggle_identical(tg, vk, backend):
    tg_card = _last(
        await tg.callback("hw_toggle:5:0:deadline:0:list")
    )
    backend.reset_items()
    vk_card = _last(
        await vk.callback(
            "hw:toggle",
            id=5,
            view="card",
            archive=0,
            sort="deadline",
            page=0,
            source="list",
        )
    )

    assert tg_card.lines == vk_card.lines
    assert "homework.toggle" in tg_card.actions
    assert "homework.toggle" in vk_card.actions


@pytest.mark.anyio
async def test_homework_files_screen_identical(tg, vk, backend):
    tg_files = _last(await tg.callback("files:5:0:deadline:0:list"))
    vk_files = _last(
        await vk.callback(
            "hw:files", id=5, archive=0, sort="deadline", page=0, source="list"
        )
    )

    assert tg_files.lines == vk_files.lines
    assert ActionID.HOMEWORK_FILES_ADD in tg_files.actions
    assert ActionID.HOMEWORK_FILES_ADD in vk_files.actions
    assert ActionID.NAV_BACK in tg_files.actions
    assert ActionID.NAV_BACK in vk_files.actions


@pytest.mark.anyio
async def test_homework_item_exposes_same_actions(tg, vk, backend):
    tg_card = _last(await tg.callback("hw_card:5:0:deadline:0:list"))
    vk_card = _last(await vk.callback("hw:card", id=5))

    for screen in (tg_card, vk_card):
        contains(screen, "математика", "параграф 12, задачи 3-5")

    assert DONE_ITEM_ACTIONS <= tg_card.actions
    assert DONE_ITEM_ACTIONS <= vk_card.actions


@pytest.mark.anyio
async def test_homework_card_is_shared_between_bots(tg, vk, backend):
    """Карточка больше не VK-only: вход в неё есть в списках обоих ботов."""
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))
    tg_card = _last(await tg.callback("hw_card:5:0:deadline:0:list"))
    vk_card = _last(await vk.callback("hw:card", id=5))

    contains(tg_card, "математика", "параграф 12, задачи 3-5")
    assert tg_card.lines == vk_card.lines
    assert "homework.open" in tg_list.actions
    assert "homework.open" in vk_list.actions


@pytest.mark.anyio
async def test_homework_add_is_free_text_only(tg, vk, backend):
    """Добавление ДЗ — свободным текстом: кнопка ведёт в существующий flow."""
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    assert ActionID.HOMEWORK_ADD_START in tg_list.actions
    assert ActionID.HOMEWORK_ADD_START in vk_list.actions

    tg_prompt = _last(await tg.callback("hw_add"))
    vk_prompt = _last(await vk.callback("hw:add"))
    assert tg_prompt.lines == vk_prompt.lines

    text = "Математика: параграф 12, задачи 3-5"
    tg_draft = _last(await tg.message(text))
    vk_draft = _last(await vk.message(text))

    assert tg_draft.lines == vk_draft.lines
    assert DRAFT_ACTIONS <= tg_draft.actions
    assert DRAFT_ACTIONS <= vk_draft.actions

    names = [name for name, _ in backend.calls]
    assert "draft_homework" in names
    assert "save_homework" not in names


@pytest.mark.anyio
async def test_homework_edit_menu_identical(tg, vk, backend):
    tg_menu = _last(await tg.callback("hw_edit:5"))
    vk_menu = _last(await vk.callback("hw:edit", id=5))

    assert tg_menu.lines == vk_menu.lines
    assert tg_menu.actions == vk_menu.actions


@pytest.mark.anyio
async def test_homework_edit_free_text_flow_identical(tg, vk, backend):
    """Карточка → текст → preview → «Применить» → карточка в обоих ботах."""
    tg_prompt = _last(await tg.callback("hw_edit:5"))
    vk_prompt = _last(await vk.callback("hw:edit", id=5))
    assert tg_prompt.lines == vk_prompt.lines
    assert tg_prompt.actions == vk_prompt.actions

    tg.session.next_message_id = 1
    tg_preview = _last(await tg.message("перенеси срок на неделю"))
    vk_preview = _last(await vk.message("перенеси срок на неделю"))
    assert tg_preview.lines == vk_preview.lines
    assert tg_preview.actions == vk_preview.actions
    assert ActionID.HOMEWORK_EDIT_PREVIEW_APPLY in tg_preview.actions

    tg_card = _last(
        await tg.callback("homework.edit.preview.apply:5", message_id=1)
    )
    vk_card = _last(
        await vk.callback("homework.edit.preview.apply", id=5)
    )
    assert tg_card.lines == vk_card.lines
    assert DONE_ITEM_ACTIONS <= vk_card.actions

    names = [name for name, _ in backend.calls]
    assert "draft_homework_edit" in names
    assert "update_homework" in names


@pytest.mark.anyio
async def test_homework_edit_cancel_returns_to_card_both(tg, vk, backend):
    tg_prompt = _last(await tg.callback("hw_edit:5"))
    vk_prompt = _last(await vk.callback("hw:edit", id=5))
    assert tg_prompt.lines == vk_prompt.lines

    tg_card = _last(await tg.callback("homework.edit.preview.cancel:5"))
    vk_card = _last(
        await vk.callback("homework.edit.preview.cancel", id=5)
    )

    assert tg_card.lines == vk_card.lines
    assert DONE_ITEM_ACTIONS <= vk_card.actions


@pytest.mark.anyio
async def test_homework_edit_no_changes_identical(tg, vk, backend):
    tg_prompt = _last(await tg.callback("hw_edit:5"))
    vk_prompt = _last(await vk.callback("hw:edit", id=5))
    assert tg_prompt.lines == vk_prompt.lines

    tg_preview = _last(await tg.message("ничего не меняй"))
    vk_preview = _last(await vk.message("ничего не меняй"))
    assert tg_preview.lines == vk_preview.lines
    assert tg_preview.actions == vk_preview.actions
    contains(tg_preview, "изменений нет")
    assert ActionID.HOMEWORK_EDIT_PREVIEW_APPLY not in tg_preview.actions


@pytest.mark.anyio
async def test_homework_edit_llm_failure_falls_back_identically(tg, vk, backend):
    backend.fail("draft_homework_edit", 503)

    tg_prompt = _last(await tg.callback("hw_edit:5"))
    vk_prompt = _last(await vk.callback("hw:edit", id=5))
    assert tg_prompt.lines == vk_prompt.lines

    tg_fallback = _last(await tg.message("перенеси срок"))
    vk_fallback = _last(await vk.message("перенеси срок"))
    assert tg_fallback.lines == vk_fallback.lines
    assert tg_fallback.actions == vk_fallback.actions
    contains(tg_fallback, "не удалось распознать правку", "вручную")
    assert ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT in tg_fallback.actions


@pytest.mark.anyio
async def test_homework_edit_clarification_identical(tg, vk, backend):
    tg_prompt = _last(await tg.callback("hw_edit:5"))
    vk_prompt = _last(await vk.callback("hw:edit", id=5))
    assert tg_prompt.lines == vk_prompt.lines

    tg_question = _last(await tg.message("уточни срок"))
    vk_question = _last(await vk.message("уточни срок"))
    assert tg_question.lines == vk_question.lines
    assert tg_question.actions == vk_question.actions

    tg_preview = _last(await tg.message("на пятницу"))
    vk_preview = _last(await vk.message("на пятницу"))
    assert tg_preview.lines == vk_preview.lines


@pytest.mark.anyio
async def test_homework_delete_confirm_identical(tg, vk, backend):
    tg_confirm = _last(await tg.callback("hw_del:5:0:deadline:0:list"))
    vk_confirm = _last(
        await vk.callback(
            "hw:delete", id=5, archive=0, sort="deadline", page=0, source="list"
        )
    )

    assert tg_confirm.lines == vk_confirm.lines
    assert tg_confirm.actions == vk_confirm.actions
    contains(tg_confirm, "удалить задание", "нельзя отменить")


@pytest.mark.anyio
async def test_homework_delete_cancel_returns_to_card(tg, vk, backend):
    tg_card = _last(await tg.callback("hw_del_cancel:5:0:deadline:0:list"))
    vk_card = _last(
        await vk.callback(
            "hw:delete_no", id=5, archive=0, sort="deadline", page=0, source="list"
        )
    )

    assert tg_card.lines == vk_card.lines
    assert DONE_ITEM_ACTIONS <= vk_card.actions


@pytest.mark.anyio
async def test_homework_empty_states_identical(tg, vk, backend):
    backend.items = []

    tg_empty = _last(await tg.message("/list"))
    vk_empty = _last(await vk.message("/list"))
    assert tg_empty.lines == vk_empty.lines
    contains(tg_empty, "актуальных заданий нет", "добавьте первое")
    assert ActionID.HOMEWORK_ADD_START in tg_empty.actions
    assert ActionID.HOMEWORK_ADD_START in vk_empty.actions

    tg_archive = _last(await tg.callback("list:archive:1:deadline"))
    vk_archive = _last(
        await vk.callback("hw:archive", archive=1, sort="deadline", page=0)
    )
    assert tg_archive.lines == vk_archive.lines
    contains(tg_archive, "в архиве пусто")


# --- 7. Расписание: просмотр ------------------------------------------------


SCHEDULE_TABS = ("today", "tomorrow", "this_week", "next_week")


@pytest.mark.anyio
async def test_schedule_today_shows_same_lessons(tg, vk, backend):
    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    day = TODAY.strftime("%d.%m")
    for screen in (tg_screen, vk_screen):
        contains(screen, "математика", day)

    has_actions([tg_screen], {ActionID.SCHEDULE_VIEW_TAB})
    has_actions([vk_screen], {ActionID.SCHEDULE_VIEW_TAB})


@pytest.mark.anyio
async def test_schedule_day_text_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    assert tg_screen.lines == vk_screen.lines
    contains(tg_screen, "показываю: 👥 общее", "математика")


@pytest.mark.anyio
async def test_schedule_view_offers_four_tabs_and_settings(tg, vk, backend):
    for tab in SCHEDULE_TABS:
        tg_screen = _last(await tg.callback(f"sched_view:{tab}"))
        vk_screen = _last(await vk.callback("sched:view", view=tab))

        assert tg_screen.lines == vk_screen.lines
        assert ActionID.SCHEDULE_VIEW_TAB in tg_screen.actions
        assert ActionID.SCHEDULE_VIEW_TAB in vk_screen.actions
        assert ActionID.SCHEDULE_MANAGE_OPEN in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_empty_state_identical(tg, vk, backend):
    backend.group["has_group_schedule"] = False
    backend.group["has_personal_schedule"] = False
    backend.entries = []

    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    assert tg_screen.lines == vk_screen.lines
    assert {
        ActionID.SCHEDULE_SCOPE_GROUP,
        ActionID.SCHEDULE_SCOPE_PERSONAL,
    } <= tg_screen.actions
    assert {
        ActionID.SCHEDULE_SCOPE_GROUP,
        ActionID.SCHEDULE_SCOPE_PERSONAL,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_scope_switch_identical(tg, vk, backend):
    backend.group["has_personal_schedule"] = True

    for view in SCHEDULE_TABS:
        tg_screen = _last(await tg.callback(f"sched_scope:personal:{view}"))
        vk_screen = _last(
            await vk.callback("sched:scope", scope="personal", view=view)
        )

        assert tg_screen.lines == vk_screen.lines
        assert tg_screen.actions == vk_screen.actions
        contains(tg_screen, "показываю: 👤 личное")


@pytest.mark.anyio
async def test_schedule_empty_personal_does_not_show_group(tg, vk, backend):
    backend.group["has_group_schedule"] = True
    backend.group["has_personal_schedule"] = False

    tg_screen = _last(await tg.callback("sched_scope:personal:today"))
    vk_screen = _last(
        await vk.callback("sched:scope", scope="personal", view="today")
    )

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    contains(tg_screen, "расписание не настроено")
    assert "математика" not in tg_screen.plain.casefold()
    assert ActionID.SCHEDULE_COPY in tg_screen.actions
    assert {
        ActionID.SCHEDULE_SCOPE_GROUP,
        ActionID.SCHEDULE_SCOPE_PERSONAL,
    } <= tg_screen.actions


@pytest.mark.anyio
async def test_schedule_day_without_lessons_identical(tg, vk, backend):
    backend.group["has_group_schedule"] = True
    backend.entries = []

    tg_screen = _last(await tg.callback("sched_view:today"))
    vk_screen = _last(await vk.callback("sched:view", view="today"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    contains(tg_screen, "занятия не проводятся")


@pytest.mark.anyio
async def test_schedule_biweekly_labels_with_dates_identical(tg, vk, backend):
    backend.group["schedule_mode"] = "biweekly"
    backend.group["current_week_parity"] = "even"

    tg_screen = _last(await tg.callback("sched_view:this_week"))
    vk_screen = _last(await vk.callback("sched:view", view="this_week"))

    assert tg_screen.lines == vk_screen.lines
    monday = TODAY - timedelta(days=TODAY.weekday())
    sunday = monday + timedelta(days=6)
    contains(
        tg_screen,
        f"текущая неделя: чётная ({monday:%d.%m}–{sunday:%d.%m})",
    )


@pytest.mark.anyio
async def test_schedule_back_from_manage_returns_same_view(tg, vk, backend):
    backend.group["has_personal_schedule"] = True

    await tg.callback("sched_view:next_week")
    await vk.callback("sched:view", view="next_week")
    tg_view = _last(await tg.callback("sched_scope:personal:next_week"))
    vk_view = _last(
        await vk.callback("sched:scope", scope="personal", view="next_week")
    )
    assert tg_view.lines == vk_view.lines

    await tg.callback("sched_cfg:personal")
    await vk.callback("sched:cfg_scope", scope="personal")
    tg_back = _last(await tg.callback("sched_back"))
    vk_back = _last(await vk.callback("sched:back"))

    assert tg_back.lines == tg_view.lines
    assert vk_back.lines == vk_view.lines
    assert tg_back.lines == vk_back.lines
    assert "• Следующая неделя •" in tg_back.buttons
    assert "• Следующая неделя •" in vk_back.buttons


@pytest.mark.anyio
async def test_vk_schedule_pagination_keeps_tabs_and_scope(vk, backend):
    backend.entries = [
        {
            "id": 100 + index,
            "weekday": WEEKDAY,
            "subject": f"Предмет {index}",
            "lesson_number": index + 1,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "every",
        }
        for index in range(10)
    ]

    first = _last(await vk.callback("sched:view", view="this_week"))
    assert len(first.buttons) <= 10
    assert "• Эта неделя •" in first.buttons
    assert "👥 Общее" in first.buttons and "👤 Личное" in first.buttons
    assert "Стр. ▶️" in first.buttons
    contains(first, "страница 1 из 2", "предмет 0")

    second = _last(
        await vk.callback(
            "sched:page", view="this_week", scope="group", page=2
        )
    )
    assert len(second.buttons) <= 10
    assert "• Эта неделя •" in second.buttons
    assert "👥 Общее" in second.buttons and "👤 Личное" in second.buttons
    contains(second, "страница 2 из 2", "предмет 8")
    assert "предмет 0" not in second.plain.casefold()


# --- 7.1. Расписание: настройка ---------------------------------------------


@pytest.mark.anyio
async def test_schedule_settings_screen_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_cfg"))
    vk_screen = _last(await vk.callback("sched:cfg"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert {
        ActionID.SCHEDULE_SCOPE_GROUP,
        ActionID.SCHEDULE_SCOPE_PERSONAL,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_settings_for_member_identical(tg, vk, backend):
    backend.group["is_owner"] = False
    backend.group["can_post"] = False

    tg_screen = _last(await tg.callback("sched_cfg"))
    vk_screen = _last(await vk.callback("sched:cfg"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_SCOPE_GROUP not in vk_screen.actions
    assert ActionID.SCHEDULE_MODE_OPEN not in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_manage_group_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_cfg:group"))
    vk_screen = _last(await vk.callback("sched:cfg_scope", scope="group"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert {
        ActionID.SCHEDULE_EDIT_DAY_OPEN,
        ActionID.SCHEDULE_IMPORT_START,
        ActionID.SCHEDULE_MODE_OPEN,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_manage_personal_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_cfg:personal"))
    vk_screen = _last(await vk.callback("sched:cfg_scope", scope="personal"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_COPY in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_manage_personal_existing_identical(tg, vk, backend):
    backend.group["has_personal_schedule"] = True

    tg_screen = _last(await tg.callback("sched_cfg:personal"))
    vk_screen = _last(await vk.callback("sched:cfg_scope", scope="personal"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_CLEAR_START in vk_screen.actions
    assert ActionID.SCHEDULE_COPY not in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_copy_and_clear_identical(tg, vk, backend):
    tg_copy = _last(await tg.callback("sched_copy"))
    vk_copy = _last(await vk.callback("sched:copy"))
    assert tg_copy.lines == vk_copy.lines
    assert vk.result == {"type": "show_snackbar", "text": "Личное расписание создано"}

    # Сброс — только после подтверждения (раздел 13.2).
    tg_confirm_screen = _last(await tg.callback("sched_clear"))
    vk_confirm_screen = _last(await vk.callback("sched:clear"))
    assert tg_confirm_screen.lines == vk_confirm_screen.lines
    contains(tg_confirm_screen, "сбросить личное расписание")
    assert "Да, сбросить" in tg_confirm_screen.buttons
    assert "Да, сбросить" in vk_confirm_screen.buttons

    tg_clear = _last(await tg.callback("sched_clear_ok"))
    vk_clear = _last(await vk.callback("sched:clear_ok"))
    assert tg_clear.lines == vk_clear.lines
    assert vk.result == {"type": "show_snackbar", "text": "Личное расписание сброшено"}


@pytest.mark.anyio
async def test_schedule_clear_cancel_identical(tg, vk, backend):
    backend.group["has_personal_schedule"] = True

    await tg.callback("sched_clear")
    await vk.callback("sched:clear")
    tg_screen = _last(await tg.callback("sched_clear_cancel"))
    vk_screen = _last(await vk.callback("sched:clear_cancel"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert backend.group["has_personal_schedule"] is True
    assert ActionID.SCHEDULE_CLEAR_START in vk_screen.actions


# --- 7.2. Расписание: пары по дням ------------------------------------------


WEEKDAY = TODAY.weekday()


@pytest.mark.anyio
async def test_schedule_day_edit_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback(f"sched_eday:group:{WEEKDAY}"))
    vk_screen = _last(
        await vk.callback("sched:eday", scope="group", weekday=WEEKDAY)
    )

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert {
        ActionID.SCHEDULE_DELETE_START,
        ActionID.SCHEDULE_ADD_START,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_delete_entry_identical(tg, vk, backend):
    backend.entries.append(
        {
            "id": 2,
            "weekday": WEEKDAY,
            "subject": "Физика",
            "lesson_number": 3,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "every",
        }
    )
    before = [dict(entry) for entry in backend.entries]

    tg_screen = _last(await tg.callback(f"sched_del:group:1:{WEEKDAY}"))
    vk_screen = _last(
        await vk.callback("sched:del", scope="group", weekday=WEEKDAY, id=1)
    )

    # Сначала одинаковое подтверждение в том же экране, без удаления.
    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert {
        ActionID.SCHEDULE_DELETE_CONFIRM,
        ActionID.SCHEDULE_DELETE_CANCEL,
    } <= vk_screen.actions

    backend.entries = [dict(entry) for entry in before]
    tg_deleted = _last(await tg.callback(f"sched_del_ok:group:1:{WEEKDAY}"))
    backend.entries = [dict(entry) for entry in before]
    vk_deleted = _last(
        await vk.callback(
            "sched:del_ok", scope="group", weekday=WEEKDAY, id=1
        )
    )

    assert tg_deleted.lines == vk_deleted.lines
    assert [entry["id"] for entry in backend.entries] == [2]
    assert vk.result == {"type": "show_snackbar", "text": "Удалено"}


@pytest.mark.anyio
async def test_schedule_add_prompt_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback(f"sched_add:group:{WEEKDAY}"))
    vk_screen = _last(
        await vk.callback("sched:add", scope="group", weekday=WEEKDAY)
    )

    assert tg_screen.lines == vk_screen.lines
    assert {ActionID.NAV_BACK} <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_fill_day_identical(tg, vk, backend):
    await tg.callback(f"sched_fill:group:{WEEKDAY}")
    await vk.callback("sched:fill", scope="group", weekday=WEEKDAY)
    before = [dict(entry) for entry in backend.entries]

    tg_preview = _last(await tg.message("Химия, Биология"))
    backend.entries = [dict(entry) for entry in before]
    vk_preview = _last(await vk.message("Химия, Биология"))

    assert tg_preview.lines == vk_preview.lines
    contains(vk_preview, "будут добавлены пары", "химия", "биология")

    tg_saved = _last(await tg.callback(f"sched_fill_ok:group:{WEEKDAY}"))
    backend.entries = [dict(entry) for entry in before]
    vk_saved = _last(
        await vk.callback("sched:fill_confirm", scope="group", weekday=WEEKDAY)
    )

    assert tg_saved.lines == vk_saved.lines
    contains(vk_saved, "химия", "биология")
    assert vk.result == {
        "type": "show_snackbar",
        "text": "✅ Добавлено пар: 2",
    }

    vk_drafts = [
        call for name, call in backend.calls if name == "draft_schedule"
    ]
    assert vk_drafts[-2:] and vk_drafts[-1]["platform"] == "vk"


@pytest.mark.anyio
async def test_schedule_add_cancel_identical(tg, vk, backend):
    await tg.callback(f"sched_add:group:{WEEKDAY}")
    await vk.callback("sched:add", scope="group", weekday=WEEKDAY)

    tg_screen = _last(await tg.callback("sched_add:cancel"))
    vk_screen = _last(await vk.callback("sched:add_cancel"))

    # Отмена возвращает на тот же экран дня, а не в пустоту.
    assert tg_screen.lines == vk_screen.lines
    assert {
        ActionID.SCHEDULE_DELETE_START,
        ActionID.SCHEDULE_ADD_START,
    } <= vk_screen.actions
    assert vk_screen.buttons


@pytest.mark.anyio
async def test_schedule_day_edit_biweekly_groups_identical(tg, vk, backend):
    backend.group["schedule_mode"] = "biweekly"
    backend.group["current_week_parity"] = "odd"
    backend.entries = [
        {
            "id": 1,
            "weekday": WEEKDAY,
            "subject": "Математика",
            "lesson_number": 1,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "every",
        },
        {
            "id": 2,
            "weekday": WEEKDAY,
            "subject": "Физика",
            "lesson_number": 2,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "even",
        },
    ]

    tg_screen = _last(await tg.callback(f"sched_eday:group:{WEEKDAY}"))
    vk_screen = _last(
        await vk.callback("sched:eday", scope="group", weekday=WEEKDAY)
    )

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    contains(tg_screen, "каждую неделю", "чётная неделя", "нечётная неделя")
    contains(tg_screen, "пар нет")


@pytest.mark.anyio
async def test_schedule_delete_cancel_identical(tg, vk, backend):
    backend.entries = [
        {
            "id": 1,
            "weekday": WEEKDAY,
            "subject": "Математика",
            "lesson_number": 1,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "every",
        }
    ]

    await tg.callback(f"sched_del:group:1:{WEEKDAY}")
    await vk.callback("sched:del", scope="group", weekday=WEEKDAY, id=1)

    tg_screen = _last(await tg.callback(f"sched_del_cancel:group:{WEEKDAY}"))
    vk_screen = _last(
        await vk.callback("sched:del_cancel", scope="group", weekday=WEEKDAY)
    )

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_DELETE_CANCEL not in vk_screen.actions
    assert {
        ActionID.SCHEDULE_DELETE_START,
        ActionID.SCHEDULE_ADD_START,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_add_biweekly_week_type_identical(tg, vk, backend):
    backend.group["schedule_mode"] = "biweekly"
    backend.group["current_week_parity"] = "odd"
    before = [dict(entry) for entry in backend.entries]

    tg_prompt = _last(await tg.callback(f"sched_add:group:{WEEKDAY}"))
    vk_prompt = _last(
        await vk.callback("sched:add", scope="group", weekday=WEEKDAY)
    )

    assert tg_prompt.lines == vk_prompt.lines
    assert tg_prompt.actions == vk_prompt.actions
    assert ActionID.SCHEDULE_PARITY_SET in vk_prompt.actions

    tg_subject = _last(
        await tg.callback(f"sched_wtype:group:{WEEKDAY}:even")
    )
    vk_subject = _last(
        await vk.callback(
            "sched:wtype", scope="group", weekday=WEEKDAY, week_type="even"
        )
    )

    assert tg_subject.lines == vk_subject.lines
    assert tg_subject.actions == vk_subject.actions

    await tg.message("Физика")
    backend.entries = [dict(entry) for entry in before]
    await vk.message("Физика")

    added = [
        call for name, call in backend.calls if name == "add_schedule_entry"
    ]
    assert added[-1]["week_type"] == "even"
    assert added[-1]["platform"] == "vk"


@pytest.mark.anyio
async def test_vk_schedule_day_pagination_keeps_day_and_scope(vk, backend):
    backend.entries = [
        {
            "id": 100 + index,
            "weekday": WEEKDAY,
            "subject": f"Предмет {index}",
            "lesson_number": index + 1,
            "lesson_time": None,
            "room": None,
            "teacher": None,
            "week_type": "every",
        }
        for index in range(9)
    ]

    first = _last(
        await vk.callback("sched:eday", scope="group", weekday=WEEKDAY)
    )
    assert len(first.buttons) <= 10
    contains(first, "страница 1 из 3", "предмет 0")
    assert sum(button.startswith("🗑") for button in first.buttons) == 4

    second = _last(
        await vk.callback(
            "sched:eday", scope="group", weekday=WEEKDAY, page=1
        )
    )
    assert len(second.buttons) <= 10
    contains(second, "страница 2 из 3", "предмет 4")
    assert "предмет 0" not in second.plain.casefold()

    third = _last(
        await vk.callback(
            "sched:eday", scope="group", weekday=WEEKDAY, page=2
        )
    )
    assert len(third.buttons) <= 10
    contains(third, "страница 3 из 3", "предмет 8")
    assert sum(button.startswith("🗑") for button in third.buttons) == 1


# --- 7.3. Расписание: режим недели ------------------------------------------


@pytest.mark.anyio
async def test_schedule_mode_menu_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_mode"))
    vk_screen = _last(await vk.callback("sched:mode_open"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    contains(tg_screen, "режим недели", "режим: одна неделя")
    assert {
        ActionID.SCHEDULE_MODE_WEEKLY,
        ActionID.SCHEDULE_MODE_BIWEEKLY,
        ActionID.NAV_BACK,
    } <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_manage_biweekly_parity_with_dates_identical(
    tg, vk, backend
):
    backend.group["schedule_mode"] = "biweekly"
    backend.group["current_week_parity"] = "even"

    tg_screen = _last(await tg.callback("sched_cfg:group"))
    vk_screen = _last(await vk.callback("sched:cfg_scope", scope="group"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    monday = TODAY - timedelta(days=TODAY.weekday())
    sunday = monday + timedelta(days=6)
    contains(
        tg_screen,
        f"текущая неделя: чётная ({monday:%d.%m}–{sunday:%d.%m})",
    )
    assert ActionID.SCHEDULE_MODE_OPEN in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_mode_cancel_returns_to_manage(tg, vk, backend):
    await tg.callback("sched_mode")
    await vk.callback("sched:mode_open")

    tg_screen = _last(await tg.callback("sched_mode_cancel"))
    vk_screen = _last(await vk.callback("sched:mode_cancel"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_MODE_OPEN in vk_screen.actions
    assert backend.group["schedule_mode"] == "weekly"


@pytest.mark.anyio
async def test_schedule_parity_cancel_keeps_mode(tg, vk, backend):
    await tg.callback("sched_mode:biweekly")
    await vk.callback("sched:mode", mode="biweekly")

    tg_screen = _last(await tg.callback("sched_parity_cancel"))
    vk_screen = _last(await vk.callback("sched:parity_cancel"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert backend.group["schedule_mode"] == "weekly"
    assert backend.group["current_week_parity"] is None


@pytest.mark.anyio
async def test_schedule_biweekly_prompt_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_mode:biweekly"))
    vk_screen = _last(await vk.callback("sched:mode", mode="biweekly"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert {ActionID.SCHEDULE_PARITY_SET, ActionID.NAV_BACK} <= vk_screen.actions


@pytest.mark.anyio
async def test_schedule_parity_set_identical(tg, vk, backend):
    await tg.callback("sched_mode:biweekly")
    await vk.callback("sched:mode", mode="biweekly")

    tg_screen = _last(await tg.callback("sched_parity:odd"))
    vk_screen = _last(await vk.callback("sched:parity", parity="odd"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert backend.group["schedule_mode"] == "biweekly"
    assert backend.group["current_week_parity"] == "odd"
    mode_calls = [
        call for name, call in backend.calls if name == "set_schedule_mode"
    ]
    assert mode_calls[-1]["platform"] == "vk"
    assert mode_calls[-1]["current_week_parity"] == "odd"


@pytest.mark.anyio
async def test_schedule_weekly_mode_identical(tg, vk, backend):
    backend.group["schedule_mode"] = "biweekly"
    backend.group["current_week_parity"] = "odd"

    tg_screen = _last(await tg.callback("sched_mode:weekly"))
    vk_screen = _last(await vk.callback("sched:mode_weekly"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert backend.group["schedule_mode"] == "weekly"
    assert backend.group["current_week_parity"] is None


# --- 7.4. Расписание: импорт ------------------------------------------------


@pytest.mark.anyio
async def test_schedule_import_prompt_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_imp:start:group"))
    vk_screen = _last(await vk.callback("sched:imp_start", scope="group"))

    assert tg_screen.lines == vk_screen.lines
    contains(vk_screen, "отправьте расписание одним сообщением", "фото")


@pytest.mark.anyio
async def test_schedule_import_preview_identical(tg, vk, backend):
    await tg.callback("sched_imp:start:group")
    await vk.callback("sched:imp_start", scope="group")

    tg_screen = _last(await tg.message("Пн: математика, физика"))
    vk_screen = _last(await vk.message("Пн: математика, физика"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_IMPORT_APPEND in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_import_save_identical(tg, vk, backend):
    await tg.callback("sched_imp:start:group")
    await vk.callback("sched:imp_start", scope="group")
    await tg.message("Пн: математика, физика")
    await vk.message("Пн: математика, физика")
    before = [dict(entry) for entry in backend.entries]

    tg_screen = _last(
        await tg.callback(
            "sched_imp:save:append", message_id=tg.session.sent[-1]["message_id"]
        )
    )
    backend.entries = [dict(entry) for entry in before]
    vk_screen = _last(await vk.callback("sched:confirm", mode="append"))

    assert tg_screen.lines == vk_screen.lines
    assert vk.result == {"type": "show_snackbar", "text": "Сохранено"}
    # После сохранения открывается «Эта неделя» в той же области (6.6).
    assert "• Эта неделя •" in vk_screen.buttons
    assert ActionID.SCHEDULE_VIEW_TAB in vk_screen.actions


@pytest.mark.anyio
async def test_schedule_import_scope_switch_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("sched_imp:start:group"))
    vk_screen = _last(await vk.callback("sched:imp_start", scope="group"))
    assert ActionID.SCHEDULE_IMPORT_SCOPE in tg_screen.actions
    # «🤖 Распознать» — platform-only отличие VK (раздел 12.1).
    assert vk_screen.actions - tg_screen.actions == {
        ActionID.SCHEDULE_IMPORT_RECOGNIZE
    }
    assert tg_screen.actions <= vk_screen.actions

    tg_switch = _last(await tg.callback("sched_imp:scope:personal"))
    vk_switch = _last(await vk.callback("sched:import_scope", scope="personal"))

    assert tg_switch.lines == vk_switch.lines
    assert "область импорта: 👤 личное" in vk_switch.lines
    assert vk_switch.actions - tg_switch.actions == {
        ActionID.SCHEDULE_IMPORT_RECOGNIZE
    }


@pytest.mark.anyio
async def test_schedule_import_replace_confirm_identical(tg, vk, backend):
    await tg.callback("sched_imp:start:group")
    await vk.callback("sched:imp_start", scope="group")
    await tg.message("Пн: математика, физика")
    await vk.message("Пн: математика, физика")

    tg_screen = _last(
        await tg.callback(
            "sched_imp:replace", message_id=tg.session.sent[-1]["message_id"]
        )
    )
    vk_screen = _last(await vk.callback("sched:replace"))

    assert tg_screen.lines == vk_screen.lines
    assert ActionID.SCHEDULE_IMPORT_REPLACE_CONFIRM in tg_screen.actions
    assert vk_screen.actions == tg_screen.actions


@pytest.mark.anyio
async def test_schedule_import_back_from_preview_identical(tg, vk, backend):
    await tg.callback("sched_imp:start:group")
    await vk.callback("sched:imp_start", scope="group")
    await tg.message("Пн: математика, физика")
    await vk.message("Пн: математика, физика")

    tg_screen = _last(
        await tg.callback(
            "sched_imp:discard", message_id=tg.session.sent[-1]["message_id"]
        )
    )
    vk_screen = _last(await vk.callback("sched:discard"))

    assert tg_screen.lines == vk_screen.lines
    assert "отбросить распознанное расписание?" in vk_screen.lines
    assert tg_screen.actions == vk_screen.actions
    assert ActionID.SCHEDULE_IMPORT_DISCARD_CONFIRM in tg_screen.actions
    assert ActionID.SCHEDULE_IMPORT_DISCARD_CANCEL in tg_screen.actions


# --- 8. Поиск ---------------------------------------------------------------


@pytest.mark.anyio
async def test_search_returns_same_items(tg, vk, backend):
    tg_screen = _last(await tg.message("/search пара"))
    vk_screen = _last(await vk.message("/search пара"))

    for screen in (tg_screen, vk_screen):
        contains(screen, "пара", "математика", "параграф 12")


@pytest.mark.anyio
async def test_search_screen_text_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/search пара"))
    vk_screen = _last(await vk.message("/search пара"))

    assert tg_screen.lines == vk_screen.lines


@pytest.mark.anyio
async def test_search_uses_list_actions(tg, vk, backend):
    """Результаты поиска — тот же список: строка открывает карточку."""
    tg_screen = _last(await tg.message("/search пара"))
    vk_screen = _last(await vk.message("/search пара"))

    assert ActionID.HOMEWORK_OPEN in tg_screen.actions
    assert ActionID.HOMEWORK_OPEN in vk_screen.actions
    assert ActionID.SEARCH_NEW in tg_screen.actions
    assert ActionID.SEARCH_NEW in vk_screen.actions
    assert ActionID.HOMEWORK_ARCHIVE_TOGGLE not in tg_screen.actions
    assert ActionID.HOMEWORK_ARCHIVE_TOGGLE not in vk_screen.actions


@pytest.mark.anyio
async def test_search_results_card_and_back_identical(tg, vk, backend):
    await tg.message("/search пара")
    await vk.message("/search пара")

    tg_card = _last(await tg.callback("hw_card:5:0:subject:0:search"))
    vk_card = _last(
        await vk.callback(
            "hw:card", id=5, archive=0, sort="subject", page=0, source="search"
        )
    )
    assert tg_card.lines == vk_card.lines

    tg_back = _last(await tg.callback("hw_back:0:subject:0:search"))
    vk_back = _last(
        await vk.callback(
            "hw:back", archive=0, sort="subject", page=0, source="search"
        )
    )
    assert tg_back.lines == vk_back.lines
    assert ActionID.SEARCH_NEW in tg_back.actions
    assert ActionID.SEARCH_NEW in vk_back.actions


@pytest.mark.anyio
async def test_search_empty_state_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/search ничего-нет"))
    vk_screen = _last(await vk.message("/search ничего-нет"))

    assert tg_screen.lines == vk_screen.lines
    contains(tg_screen, "ничего не найдено", "другие слова")
    assert ActionID.SEARCH_NEW in tg_screen.actions
    assert ActionID.SEARCH_NEW in vk_screen.actions


# --- 9. Ошибка API ----------------------------------------------------------


@pytest.mark.anyio
async def test_api_error_text_identical(tg, vk, backend):
    backend.fail("list_homework", 503)

    tg_screen = _last(await tg.message("/list"))
    vk_screen = _last(await vk.message("/list"))

    assert tg_screen.plain.strip() == vk_screen.plain.strip()
    assert "сервис временно недоступен" in tg_screen.plain.casefold()


@pytest.mark.anyio
async def test_schedule_5xx_is_service_text_not_group_or_llm(tg, vk, backend):
    """5xx на просмотре расписания не выдаётся за «нет группы» или сбой LLM."""
    backend.fail("list_schedule", 503)

    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    assert tg_screen.plain.strip() == vk_screen.plain.strip()
    plain = tg_screen.plain.casefold()
    assert "сервис временно недоступен" in plain
    assert "не в группе" not in plain
    assert "распознавания" not in plain


# --- 10. Приём ДЗ свободным текстом ------------------------------------------


@pytest.mark.anyio
async def test_free_text_homework_preview_identical(tg, vk, backend):
    text = "Математика: параграф 12, задачи 3-5"

    tg_screen = _last(await tg.message(text))
    vk_screen = _last(await vk.message(text))

    for screen in (tg_screen, vk_screen):
        contains(
            screen,
            "понял так",
            "для группы",
            "математика",
            "параграф 12, задачи 3-5",
            DEADLINE_LABEL,
        )
        assert DRAFT_ACTIONS <= screen.actions

    # Тот же сценарий, тот же экран: VK повторяет эталон слово в слово.
    assert tg_screen.lines == vk_screen.lines

    # Свободный текст идёт через черновик, а не прямо в save_homework.
    names = [name for name, _ in backend.calls]
    assert "draft_homework" in names
    assert "save_homework" not in names
    assert any(
        call.get("platform") == "vk"
        for name, call in backend.calls
        if name == "draft_homework"
    )


@pytest.mark.anyio
async def test_free_text_homework_attachments_identical(tg, vk, backend):
    text = "Математика: параграф 12"

    tg_screen = _last(
        await tg.message(None, photo=photo_sizes(), caption=text)
    )
    vk_screen = _last(await vk.message(text, raw=_vk_photo()))

    for screen in (tg_screen, vk_screen):
        contains(screen, "вложения: 1 шт.", "параграф 12")
        assert DRAFT_ACTIONS <= screen.actions
    assert tg_screen.lines == vk_screen.lines
    assert "save_homework" not in [name for name, _ in backend.calls]


@pytest.mark.anyio
async def test_free_text_duplicate_offers_skip_identical(tg, vk, backend):
    text = "Математика дубликат"

    tg_screen = _last(await tg.message(text))
    vk_screen = _last(await vk.message(text))

    for screen in (tg_screen, vk_screen):
        contains(screen, "похоже, это уже было", "параграф 12, задачи 3-5")
        assert DRAFT_DUPLICATE_ACTIONS <= screen.actions
    assert tg_screen.lines == vk_screen.lines


@pytest.mark.anyio
async def test_free_text_duplicate_skip_does_not_save(tg, vk, backend):
    text = "Математика дубликат"
    await tg.message(text)
    await vk.message(text)

    tg_screen = _last(await tg.callback("hw:dup_skip", message_id=1))
    vk_screen = _last(await vk.callback("hw:draft_dup_skip"))

    # «Не добавлять» возвращает к списку, а не оставляет тупиковый текст.
    for screen in (tg_screen, vk_screen):
        contains(screen, "параграф 12", "физика")
        assert ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM not in screen.actions
    assert tg_screen.lines == vk_screen.lines
    assert backend.saved == []


@pytest.mark.anyio
async def test_free_text_clarification_reparses_identical(tg, vk, backend):
    text = "Математика параграф 12"
    await tg.message(text)
    await vk.message(text)

    # Кнопка «Уточнить» привязана к предпросмотру (в TG — по id сообщения).
    await tg.callback("hw:clarify", message_id=1)
    await vk.callback("hw:draft_clarify")

    tg_screen = _last(await tg.message("это физика"))
    vk_screen = _last(await vk.message("это физика"))

    for screen in (tg_screen, vk_screen):
        contains(screen, "физика", "математика параграф 12")
        assert DRAFT_ACTIONS <= screen.actions
    assert tg_screen.lines == vk_screen.lines

    draft_calls = [
        call for name, call in backend.calls if name == "draft_homework"
    ]
    assert draft_calls[-1]["clarifications"] == ["это физика"]


@pytest.mark.anyio
async def test_free_text_confirm_saves_identical(tg, vk, backend):
    text = "Математика: параграф 12"
    await tg.message(text)
    await vk.message(text)

    tg_screen = _last(await tg.callback("hw:confirm", message_id=1))
    vk_screen = _last(await vk.callback("hw:draft_confirm"))

    # После сохранения открывается карточка нового задания (раздел 2.2).
    for screen in (tg_screen, vk_screen):
        contains(screen, "задание", "математика", "параграф 12", f"срок: {DEADLINE_LABEL}")
        assert ActionID.HOMEWORK_CARD_BACK in screen.actions
    assert tg_screen.lines == vk_screen.lines

    assert len(backend.saved) == 2
    vk_saved = backend.saved[-1]
    assert vk_saved["platform"] == "vk"
    assert vk_saved["scope"] == "group"


@pytest.mark.anyio
async def test_free_text_cancel_does_not_save(tg, vk, backend):
    text = "Математика: параграф 12"
    await tg.message(text)
    await vk.message(text)

    tg_screen = _last(await tg.callback("hw:cancel", message_id=1))
    vk_screen = _last(await vk.callback("hw:draft_cancel"))

    # «Отмена» возвращает к списку и ничего не сохраняет.
    for screen in (tg_screen, vk_screen):
        contains(screen, "параграф 12", "физика")
        assert ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM not in screen.actions
    assert tg_screen.lines == vk_screen.lines
    assert backend.saved == []


@pytest.mark.anyio
async def test_free_text_scope_toggle_identical(tg, vk, backend):
    text = "Математика: параграф 12"
    await tg.message(text)
    await vk.message(text)

    tg_screen = _last(await tg.callback("hw_scope:toggle", message_id=1))
    vk_screen = _last(await vk.callback("hw:draft_scope"))

    for screen in (tg_screen, vk_screen):
        contains(screen, "только для себя")
    assert tg_screen.lines == vk_screen.lines


@pytest.mark.anyio
async def test_free_text_add_attachment_to_preview_identical(tg, vk, backend):
    text = "Математика: параграф 12"
    await tg.message(text)
    await vk.message(text)

    tg_screen = _last(await tg.message(None, photo=photo_sizes()))
    vk_screen = _last(await vk.message("", raw=_vk_photo()))

    for screen in (tg_screen, vk_screen):
        contains(screen, "вложения: 1 шт.", "параграф 12")
        assert DRAFT_ACTIONS <= screen.actions
    assert tg_screen.lines == vk_screen.lines


@pytest.mark.anyio
async def test_free_text_api_error_identical(tg, vk, backend):
    backend.fail("draft_homework", 503)

    tg_screen = _last(await tg.message("Математика параграф 12"))
    vk_screen = _last(await vk.message("Математика параграф 12"))

    # Ошибка LLM не тупик: открывается ручное заполнение с уже введённым
    # текстом, а не общее «сервис недоступен».
    for screen in (tg_screen, vk_screen):
        contains(
            screen,
            "не удалось распознать задание. заполните поля вручную.",
            "математика параграф 12",
        )
        assert ActionID.HOMEWORK_ADD_MANUAL_DESCRIPTION in screen.actions
        assert ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM in screen.actions
    assert tg_screen.plain.strip() == vk_screen.plain.strip()


# --- 11. Ручное заполнение без LLM (Шаг 29.5b) -------------------------------


@pytest.mark.anyio
async def test_free_text_manual_fallback_fill_and_confirm(tg, vk, backend):
    """503 от LLM: тот же экран, правка описания текстом и сохранение."""
    backend.fail("draft_homework", 503)

    await tg.message("матан №5")
    await vk.message("матан №5")

    await tg.callback("homework.add.manual.description", message_id=1)
    await vk.callback("homework.add.manual.description")

    tg_screen = _last(await tg.message("№5, стр. 12"))
    vk_screen = _last(await vk.message("№5, стр. 12"))
    for screen in (tg_screen, vk_screen):
        contains(
            screen,
            "не удалось распознать задание. заполните поля вручную.",
            "№5, стр. 12",
        )
        assert ActionID.HOMEWORK_ADD_MANUAL_DEADLINE in screen.actions
    assert tg_screen.lines == vk_screen.lines

    tg_card = _last(
        await tg.callback("homework.add.preview.confirm", message_id=1)
    )
    vk_card = _last(await vk.callback("homework.add.preview.confirm"))
    for screen in (tg_card, vk_card):
        contains(screen, "задание", "№5, стр. 12")
        assert ActionID.HOMEWORK_CARD_BACK in screen.actions
    assert tg_card.lines == vk_card.lines

    assert len(backend.saved) == 2
    assert backend.saved[-1]["platform"] == "vk"
    assert backend.saved[-1]["description"] == "№5, стр. 12"


@pytest.mark.anyio
async def test_free_text_manual_fallback_keeps_attachment(tg, vk, backend):
    backend.fail("draft_homework", 503)

    tg_screen = _last(
        await tg.message(None, photo=photo_sizes(), caption="матан №5")
    )
    vk_screen = _last(await vk.message("матан №5", raw=_vk_photo()))

    for screen in (tg_screen, vk_screen):
        contains(screen, "вложения: 1 шт.", "матан №5")
    assert tg_screen.lines == vk_screen.lines


@pytest.mark.anyio
async def test_free_text_duplicate_force_saves_new_item(tg, vk, backend):
    """«Добавить всё равно» создаёт новое задание без duplicate_of_id."""
    text = "Математика дубликат"
    await tg.message(text)
    await vk.message(text)

    tg_card = _last(
        await tg.callback(
            "homework.add.preview.duplicate.force", message_id=1
        )
    )
    vk_card = _last(
        await vk.callback("homework.add.preview.duplicate.force")
    )

    for screen in (tg_card, vk_card):
        contains(screen, "задание", "математика дубликат")
    assert tg_card.lines == vk_card.lines

    save_calls = [call for name, call in backend.calls if name == "save_homework"]
    assert len(save_calls) == 2
    assert all(call["duplicate_of_id"] is None for call in save_calls)


@pytest.mark.anyio
async def test_free_text_scope_toggle_saves_selected_scope(tg, vk, backend):
    text = "Математика: параграф 12"
    await tg.message(text)
    await vk.message(text)

    await tg.callback("homework.add.preview.scope", message_id=1)
    await vk.callback("homework.add.preview.scope")

    await tg.callback("homework.add.preview.confirm", message_id=1)
    await vk.callback("homework.add.preview.confirm")

    assert [item["scope"] for item in backend.saved] == ["personal", "personal"]
