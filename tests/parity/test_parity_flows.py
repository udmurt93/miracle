"""Smoke-сценарии паритета TG и VK (Шаг 28.1).

Один сценарий прогоняется через оба бота на общей заглушке бэкенда:

- зелёные тесты проверяют контракт, который уже выполняется: одинаковые факты
  и одинаковые логические действия;
- `xfail(strict=True)` фиксируют известные расхождения VK с эталоном TG.
  Когда VK исправят, тест станет `XPASS(strict)` — маркер пора снять
  (реестр расхождений: `docs/BOT_PARITY.md`).

Стенд не требует `.env`, БД, сети, реального Telegram/VK и LLM.
"""

from __future__ import annotations

import pytest

from tests.parity.harness import (
    TODAY,
    Screen,
    actions_of,
    contains,
    has_actions,
    screen_with,
)
from tests.unit.conftest import photo_sizes

SECTIONS = {"📋 Задания", "📅 Расписание", "🔍 Поиск", "👥 Группа"}
DONE_ITEM_ACTIONS = {
    "homework.toggle",
    "homework.files",
    "homework.edit",
    "homework.delete",
}
DRAFT_ACTIONS = {
    "homework.draft.confirm",
    "homework.draft.clarify",
    "homework.draft.cancel",
}
DRAFT_DUPLICATE_ACTIONS = DRAFT_ACTIONS | {"homework.draft.duplicate_skip"}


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

    has_actions(tg_screens, {"menu:" + value.casefold() for value in SECTIONS})
    has_actions(vk_screens, {"menu:" + value.casefold() for value in SECTIONS})


@pytest.mark.xfail(
    strict=True,
    reason=(
        "VK /start показывает карточку «👥 Группа: <имя>» со списком участников, "
        "TG — «Ваша группа» без участников"
    ),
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


@pytest.mark.xfail(
    strict=True,
    reason=(
        "VK-меню добавляет «➕ Добавить ДЗ» и «🔔 Уведомления», которых нет "
        "в нижнем меню TG"
    ),
)
@pytest.mark.anyio
async def test_main_menu_buttons_identical(tg, vk, backend):
    tg_buttons = {b for s in await tg.message("/start") for b in s.buttons}
    vk_buttons = {b for s in await vk.message("/start") for b in s.buttons}

    assert tg_buttons == vk_buttons


# --- 3. Список ДЗ -----------------------------------------------------------


@pytest.mark.anyio
async def test_homework_list_shows_same_items(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    for screen in (tg_list, vk_list):
        contains(screen, "математика", "параграф 12, задачи 3-5", "11.12")
        contains(screen, "физика", "лабораторная работа")
        assert "homework.archive" in screen.actions

    assert {"homework.archive"} <= tg_list.actions & vk_list.actions


@pytest.mark.xfail(
    strict=True,
    reason=(
        "VK-список добавляет строку «Область: …», режет по 4 задания и пишет "
        "«N. Предмет: описание»; TG группирует по предметам"
    ),
)
@pytest.mark.anyio
async def test_homework_list_text_identical(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    assert tg_list.lines == vk_list.lines


@pytest.mark.xfail(
    strict=True,
    reason=(
        "TG отмечает выполнение кнопкой прямо в списке, VK сначала открывает "
        "карточку задания"
    ),
)
@pytest.mark.anyio
async def test_homework_list_exposes_toggle_inline(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_list = _last(await vk.message("/list"))

    assert "homework.toggle" in tg_list.actions
    assert "homework.toggle" in vk_list.actions


# --- 4. Карточка ДЗ ---------------------------------------------------------


@pytest.mark.anyio
async def test_homework_item_exposes_same_actions(tg, vk, backend):
    tg_list = _last(await tg.message("/list"))
    vk_card = _last(await vk.callback("hw:card", id=5))

    for screen in (tg_list, vk_card):
        contains(screen, "математика", "параграф 12, задачи 3-5")

    assert DONE_ITEM_ACTIONS <= tg_list.actions
    assert DONE_ITEM_ACTIONS <= vk_card.actions


@pytest.mark.xfail(
    strict=True,
    reason=(
        "в TG нет отдельного экрана карточки: поля показаны в списке/меню "
        "правки, в VK — отдельная карточка «📋 Задание»"
    ),
)
@pytest.mark.anyio
async def test_homework_item_screen_text_identical(tg, vk, backend):
    tg_card = _last(await tg.callback("hw_edit:5"))
    vk_card = _last(await vk.callback("hw:card", id=5))

    assert tg_card.lines == vk_card.lines


# --- 5. Расписание ----------------------------------------------------------


@pytest.mark.anyio
async def test_schedule_today_shows_same_lessons(tg, vk, backend):
    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    day = TODAY.strftime("%d.%m")
    for screen in (tg_screen, vk_screen):
        contains(screen, "математика", day)

    has_actions([tg_screen], {"schedule.view"})
    has_actions([vk_screen], {"schedule.view"})


@pytest.mark.xfail(
    strict=True,
    reason=(
        "VK печатает «Расписание на 09.12 (среда)», строку области и "
        "время/кабинет/преподавателя; TG — дату, источник и только предметы"
    ),
)
@pytest.mark.anyio
async def test_schedule_day_text_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/schedule"))
    vk_screen = _last(await vk.message("/schedule"))

    assert tg_screen.lines == vk_screen.lines


# --- 6. Поиск ---------------------------------------------------------------


@pytest.mark.anyio
async def test_search_returns_same_items(tg, vk, backend):
    tg_screen = _last(await tg.message("/search пара"))
    vk_screen = _last(await vk.message("/search пара"))

    for screen in (tg_screen, vk_screen):
        contains(screen, "пара", "математика", "параграф 12")


@pytest.mark.xfail(
    strict=True,
    reason=(
        "VK: «🔍 Поиск: <запрос>» и строка области; TG: "
        "«Найдено по запросу «…»» и список без области"
    ),
)
@pytest.mark.anyio
async def test_search_screen_text_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/search пара"))
    vk_screen = _last(await vk.message("/search пара"))

    assert tg_screen.lines == vk_screen.lines


# --- 7. Ошибка API ----------------------------------------------------------


@pytest.mark.anyio
async def test_api_error_text_identical(tg, vk, backend):
    backend.fail("list_homework", 503)

    tg_screen = _last(await tg.message("/list"))
    vk_screen = _last(await vk.message("/list"))

    assert tg_screen.plain.strip() == vk_screen.plain.strip()
    assert "сервис временно недоступен" in tg_screen.plain.casefold()


# --- 8. Приём ДЗ свободным текстом ------------------------------------------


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
            "11.12",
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

    for screen in (tg_screen, vk_screen):
        contains(screen, "дубликат не создан")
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

    for screen in (tg_screen, vk_screen):
        contains(screen, "записал", "[математика]", "параграф 12", "срок: 11.12")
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

    for screen in (tg_screen, vk_screen):
        contains(screen, "отменено, задание не записано")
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

    assert tg_screen.plain.strip() == vk_screen.plain.strip()
    assert "сервис временно недоступен" in tg_screen.plain.casefold()
