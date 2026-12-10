"""Инварианты общего слоя `bot_shared` (Шаг 29.2).

Проверяем, что каталоги действий и экранов остаются согласованными с
`docs/BOT_UX.md`: уникальные ID, корректная навигация, существующие Action ID
в метаданных экранов и непустые уникальные подписи.
"""

from __future__ import annotations

import ast
from pathlib import Path

from bot_shared import labels
from bot_shared.actions import (
    ACTION_IDS,
    LEGACY_ALIASES,
    ActionID,
    canonical_action,
    is_known_action,
)
from bot_shared.screens import SCREENS, ScreenKind

BOT_SHARED_DIR = Path(__file__).resolve().parents[2] / "bot_shared"

# Раздел 3 UX-контракта: ровно эти Screen ID.
EXPECTED_SCREEN_IDS = {
    "menu.main",
    "group.card",
    "group.members",
    "group.settings",
    "group.leave",
    "schedule.view.today",
    "schedule.view.tomorrow",
    "schedule.view.this_week",
    "schedule.view.next_week",
    "schedule.manage",
    "schedule.edit.day",
    "schedule.import",
    "homework.list",
    "homework.card",
    "homework.files",
    "homework.add.preview",
    "homework.edit.preview",
    "search.prompt",
    "search.results",
    "notifications.settings",
    "notifications.time",
    "notifications.timezone",
    "onboarding.start",
    "onboarding.create",
    "onboarding.join",
}


# --- Действия ---------------------------------------------------------------


def test_action_ids_are_unique_and_non_empty() -> None:
    values = [action.value for action in ActionID]
    assert len(values) == len(set(values))
    assert all(value.strip() for value in values)
    assert ACTION_IDS == set(values)


def test_action_ids_do_not_contain_transport_details() -> None:
    # Action ID — смысл, а не callback_data/payload.
    assert not any(value.startswith((":", "{", "hw")) for value in ACTION_IDS)


def test_legacy_aliases_are_non_empty_and_point_to_catalog() -> None:
    assert LEGACY_ALIASES
    for old, mapped in LEGACY_ALIASES.items():
        assert old.strip(), "пустой старый ID"
        assert isinstance(mapped, ActionID)
        assert mapped.value in ACTION_IDS


def test_canonical_action_maps_every_legacy_id() -> None:
    for old, mapped in LEGACY_ALIASES.items():
        assert canonical_action(old) == mapped.value


def test_homework_edit_action_ids_and_legacy_aliases() -> None:
    """Канонические Action ID LLM-правки и старые callback-алиасы."""
    assert ActionID.HOMEWORK_EDIT_START.value == "homework.edit.start"
    assert ActionID.HOMEWORK_EDIT_PREVIEW_APPLY.value == (
        "homework.edit.preview.apply"
    )
    assert ActionID.HOMEWORK_EDIT_PREVIEW_CLARIFY.value == (
        "homework.edit.preview.clarify"
    )
    assert ActionID.HOMEWORK_EDIT_PREVIEW_BACK.value == (
        "homework.edit.preview.back"
    )
    assert ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL.value == (
        "homework.edit.preview.cancel"
    )
    assert ActionID.HOMEWORK_EDIT_MANUAL.value == "homework.edit.manual"
    assert ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT.value == (
        "homework.edit.manual.subject"
    )
    assert ActionID.HOMEWORK_EDIT_MANUAL_DESCRIPTION.value == (
        "homework.edit.manual.description"
    )
    assert ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE.value == (
        "homework.edit.manual.deadline"
    )
    assert ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE_NONE.value == (
        "homework.edit.manual.deadline.none"
    )

    # Старые callback'и остаются рабочими алиасами.
    assert canonical_action("hw_edit") == ActionID.HOMEWORK_EDIT_START.value
    assert canonical_action("hw_edit_back") == (
        ActionID.HOMEWORK_EDIT_PREVIEW_BACK.value
    )
    assert canonical_action("hw_edit_cancel") == (
        ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL.value
    )
    assert canonical_action("hw_ed_subj") == (
        ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT.value
    )
    assert canonical_action("hw_ed_desc") == (
        ActionID.HOMEWORK_EDIT_MANUAL_DESCRIPTION.value
    )
    assert canonical_action("hw_ed_date") == (
        ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE.value
    )


def test_canonical_action_keeps_catalog_ids() -> None:
    for action in ActionID:
        assert canonical_action(action) == action.value


def test_canonical_action_maps_menu_labels() -> None:
    assert canonical_action("menu:📋 задания") == ActionID.MENU_HOMEWORK
    assert canonical_action("menu:📅 расписание") == ActionID.MENU_SCHEDULE
    assert canonical_action("menu:🔍 поиск") == ActionID.MENU_SEARCH
    assert canonical_action("menu:👥 группа") == ActionID.MENU_GROUP


def test_unknown_action_stays_visible() -> None:
    # Неизвестное не подменяем молча: тесты паритета должны это заметить.
    assert canonical_action("legacy.unknown") == "legacy.unknown"
    assert not is_known_action("legacy.unknown")


# --- Экраны -----------------------------------------------------------------


def test_screen_ids_match_ux_contract() -> None:
    assert set(SCREENS) == EXPECTED_SCREEN_IDS
    assert len(SCREENS) == len(EXPECTED_SCREEN_IDS)


def test_screen_ids_and_titles_are_non_empty() -> None:
    for screen_id, spec in SCREENS.items():
        assert screen_id == spec.id
        assert spec.title.strip()
        assert spec.kind in set(ScreenKind)


def test_root_screens_have_no_back() -> None:
    for spec in SCREENS.values():
        if spec.kind is ScreenKind.ROOT:
            assert spec.back is None
            assert spec.back_action is None


def test_sub_and_input_screens_have_existing_parent() -> None:
    for spec in SCREENS.values():
        if spec.kind in (ScreenKind.SUB, ScreenKind.INPUT):
            assert spec.back in SCREENS, f"{spec.id}: неизвестный родитель {spec.back}"
            assert spec.back_action == ActionID.NAV_BACK


def test_modal_screens_have_cancel_instead_of_back() -> None:
    for spec in SCREENS.values():
        if spec.kind is ScreenKind.MODAL:
            assert spec.back is None
            assert spec.cancel is not None
            assert spec.cancel in ACTION_IDS


def test_screen_actions_reference_catalog() -> None:
    for spec in SCREENS.values():
        referenced = [*spec.primary, *spec.secondary, spec.back_action, spec.cancel]
        for action in referenced:
            if action is not None:
                assert action in ACTION_IDS, f"{spec.id}: неизвестное действие {action}"


# --- Подписи ----------------------------------------------------------------


def _label_values() -> dict[str, str]:
    return {
        name: value
        for name, value in vars(labels).items()
        if name.startswith("BTN_") and isinstance(value, str)
    }


def test_labels_are_non_empty_and_unique() -> None:
    values = _label_values()
    assert values
    for name, value in values.items():
        assert value.strip(), f"{name} пустая"
    duplicates = {
        value for value in values.values() if list(values.values()).count(value) > 1
    }
    assert not duplicates, f"дубли подписей: {sorted(duplicates)}"


def test_labels_keep_canonical_main_menu() -> None:
    assert labels.BTN_HOMEWORK == "📋 Задания"
    assert labels.BTN_SCHEDULE == "📅 Расписание"
    assert labels.BTN_SEARCH == "🔍 Поиск"
    assert labels.BTN_GROUP == "👥 Группа"


def test_schedule_mode_labels_and_action() -> None:
    assert labels.BTN_MODE_PARITY == "🔄 Режим/чётность"
    assert labels.BTN_MODE_WEEKLY == "Одна неделя"
    assert labels.BTN_MODE_BIWEEKLY == "Две недели"
    assert labels.BTN_YES_RESET == "Да, сбросить"
    assert ActionID.SCHEDULE_MODE_OPEN.value == "schedule.mode.open"
    assert is_known_action(ActionID.SCHEDULE_MODE_OPEN)


# --- Чистота слоя -----------------------------------------------------------
def test_bot_shared_has_no_transport_imports() -> None:
    forbidden = {"aiogram", "vk_bot", "vk_api", "bot", "backend"}
    for path in BOT_SHARED_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                roots = {(node.module or "").split(".")[0]}
            else:
                continue
            assert not (roots & forbidden), f"{path.name}: запрещённый импорт {roots}"


# --- Шаг 29.8: онбординг и ошибки -----------------------------------------


def test_onboarding_action_ids_and_legacy_aliases() -> None:
    assert ActionID.ONBOARDING_START.value == 'onboarding.start'
    assert ActionID.ONBOARDING_CREATE.value == 'onboarding.create'
    assert ActionID.ONBOARDING_CREATE_CONFIRM.value == 'onboarding.create.confirm'
    assert ActionID.ONBOARDING_CREATE_CANCEL.value == 'onboarding.create.cancel'
    assert ActionID.ONBOARDING_JOIN.value == 'onboarding.join'
    assert ActionID.ONBOARDING_JOIN_SUBMIT.value == 'onboarding.join.submit'
    assert ActionID.ONBOARDING_JOIN_CANCEL.value == 'onboarding.join.cancel'

    assert canonical_action('onboarding:create') == ActionID.ONBOARDING_CREATE.value
    assert canonical_action('onboarding:join') == ActionID.ONBOARDING_JOIN.value
    assert canonical_action('cancel') == ActionID.ONBOARDING_JOIN_CANCEL.value


def test_api_error_text_maps_status_and_network() -> None:
    from bot_shared.texts import GENERIC_ERROR_TEXT, SERVICE_UNAVAILABLE_TEXT, api_error_text

    assert api_error_text(503) == SERVICE_UNAVAILABLE_TEXT
    assert api_error_text(None) == SERVICE_UNAVAILABLE_TEXT
    assert api_error_text(404) == GENERIC_ERROR_TEXT
    assert api_error_text(403) == GENERIC_ERROR_TEXT


def test_onboarding_and_error_texts_are_canonical() -> None:
    from bot_shared import texts

    assert texts.ONBOARDING_START_TEXT == (
        "У вас ещё нет группы. Создайте свою или присоединитесь по коду."
    )
    assert texts.ONBOARDING_CREATE_CONFIRM_TEXT == (
        "Создать группу? Вы станете её владельцем."
    )
    assert texts.ONBOARDING_JOIN_PROMPT_TEXT == (
        "Пришлите код приглашения текстом."
    )
    assert texts.INVALID_INVITE_CODE_TEXT == (
        "Код приглашения не найден — возможно, он устарел."
    )
    assert texts.NOT_IN_GROUP_TEXT == (
        "Вы не в группе. Создайте её или присоединитесь по коду."
    )
    assert texts.OWNER_ONLY_TEXT == "Доступно только владельцу группы."
    assert texts.SERVICE_UNAVAILABLE_TEXT == (
        "Сервис временно недоступен, попробуйте через минуту."
    )
    assert texts.GENERIC_ERROR_TEXT == "Что-то пошло не так. Попробуйте позже."
    assert texts.STALE_PREVIEW_TEXT == (
        "Предпросмотр устарел. Откройте карточку заново."
    )
    assert texts.HOMEWORK_EDIT_STALE_PREVIEW_TEXT is texts.STALE_PREVIEW_TEXT
