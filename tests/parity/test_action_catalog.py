"""Инвариант каталога: все действия стенда входят в `bot_shared.actions`.

Стенд извлекает действия из реальных кнопок обоих ботов. Старые логические ID
(`homework.draft.confirm`, `group.back`, `notifications.open` и т.п.)
нормализуются `canonical_action()`; неизвестное действие означает, что
извлечение или каталог разошлись с `docs/BOT_UX.md`.
"""

from __future__ import annotations

import pytest

from bot_shared.actions import ACTION_IDS, canonical_action
from tests.parity import harness
from tests.parity.harness import actions_of


def _extraction_table_actions() -> set[str]:
    """Все старые ID, которые стенд может достать из callback/payload."""
    return {mapped for _, mapped in harness._TG_CALLBACK_ACTIONS} | set(
        harness._VK_COMMAND_ACTIONS.values()
    )


def test_extraction_tables_canonicalize_into_catalog() -> None:
    unknown = sorted(
        raw
        for raw in _extraction_table_actions()
        if canonical_action(str(raw)) not in ACTION_IDS
    )
    assert not unknown, f"вне каталога: {unknown}"


def test_label_fallbacks_canonicalize_into_catalog() -> None:
    labels = (
        "✅ Готово",
        "↩️ Снять отметку",
        "📎 Файлы",
        "✏️ Изменить",
        "🗑 Удалить",
        "🗄 Архив",
        "📋 Актуальные",
        "◀️ Назад",
        "📚 Предмет",
        "📝 Описание",
        "📅 Срок",
    )
    extracted = {
        raw for raw in map(harness._action_from_label, labels) if raw is not None
    }
    assert extracted
    unknown = sorted(
        raw for raw in extracted if canonical_action(raw) not in ACTION_IDS
    )
    assert not unknown, f"вне каталога: {unknown}"


@pytest.mark.anyio
async def test_tg_screens_use_only_catalog_actions(tg, backend) -> None:
    screens = []
    screens += await tg.message("/start")
    screens += await tg.message("/group")
    screens += await tg.message("/list")
    screens += await tg.message("/schedule")
    screens += await tg.callback("sched_cfg")
    screens += await tg.callback("sched_cfg:group")
    screens += await tg.message("Математика: параграф 12")
    unknown = sorted(actions_of(screens) - ACTION_IDS)
    assert not unknown, f"TG: действия вне каталога: {unknown}"


@pytest.mark.anyio
async def test_vk_screens_use_only_catalog_actions(vk, backend) -> None:
    screens = []
    screens += await vk.message("/start")
    screens += await vk.message("/group")
    screens += await vk.message("/list")
    screens += await vk.message("/schedule")
    screens += await vk.callback("sched:cfg")
    screens += await vk.callback("sched:cfg_scope", scope="group")
    screens += await vk.message("Математика: параграф 12")
    unknown = sorted(actions_of(screens) - ACTION_IDS)
    assert not unknown, f"VK: действия вне каталога: {unknown}"
