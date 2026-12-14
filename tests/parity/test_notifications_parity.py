"""Паритет уведомлений и типизированных ошибок (Шаг 28.6).

Те же экраны и поток, что в Telegram: единый экран настроек, подменю времени
и часового пояса, ручной ввод времени и одинаковые тексты ошибок.

VK ограничивает inline-клавиатуру 10 кнопками, поэтому часовые пояса
разбиты на страницы — единственное разрешённое транспортное отличие
(`docs/BOT_PARITY.md`).
"""

from __future__ import annotations

import pytest

from tests.parity.harness import NOTIFICATION_SETTINGS, Screen, contains


def _last(screens: list[Screen]) -> Screen:
    assert screens, "бот ничего не отправил"
    return screens[-1]


def _tg_toast(tg) -> str:
    assert tg.session.answered, "TG не ответил на callback"
    return tg.session.answered[-1]["text"] or ""


def _vk_toast(vk) -> str:
    assert vk.result is not None, "VK не вернул ответ на callback"
    return vk.result.get("text") or ""


# --- Экран настроек ---------------------------------------------------------


@pytest.mark.anyio
async def test_notification_settings_screen_identical(tg, vk, backend):
    tg_screen = _last(await tg.message("/notifications"))
    vk_screen = _last(await vk.message("/notifications"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.buttons == vk_screen.buttons
    assert tg_screen.actions == vk_screen.actions
    for screen in (tg_screen, vk_screen):
        contains(
            screen,
            "настройки уведомлений",
            "статус: ✅ включены",
            "время отправки: ⏰ 19:00",
            "напоминания: каждый день за 1 день до сдачи",
            "просроченные: ✅ включены",
            "часовой пояс: utc+3 (мск) (авто)",
        )


@pytest.mark.anyio
async def test_notifications_open_from_group_screen_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:open"))
    vk_screen = _last(await vk.callback("notif:open"))

    assert tg_screen.lines == vk_screen.lines
    assert tg_screen.actions == vk_screen.actions


# --- Переключатели ----------------------------------------------------------


@pytest.mark.anyio
async def test_notifications_enabled_toggle_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:toggle_enabled"))
    backend.notifications = dict(NOTIFICATION_SETTINGS)
    vk_screen = _last(await vk.callback("notif:toggle"))

    assert tg_screen.lines == vk_screen.lines
    assert _tg_toast(tg) == _vk_toast(vk) == "Уведомления выключены"
    assert backend.notifications["enabled"] is False
    assert any(
        call.get("platform") == "vk"
        for name, call in backend.calls
        if name == "update_notification_settings"
    )


@pytest.mark.anyio
async def test_overdue_toggle_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:toggle_overdue"))
    backend.notifications = dict(NOTIFICATION_SETTINGS)
    vk_screen = _last(await vk.callback("notif:overdue"))

    assert tg_screen.lines == vk_screen.lines
    assert _tg_toast(tg) == _vk_toast(vk) == "Просроченные скрыты"
    assert backend.notifications["include_overdue"] is False


@pytest.mark.anyio
async def test_lead_days_input_identical(tg, vk, backend):
    tg_prompt = _last(await tg.callback("notif:lead_days"))
    vk_prompt = _last(await vk.callback("notif:lead_days"))

    assert tg_prompt.lines == vk_prompt.lines
    contains(tg_prompt, "за сколько дней", "0 до 30")

    tg_screen = _last(await tg.message("2"))
    vk_screen = _last(await vk.message("2"))

    assert tg_screen.lines == vk_screen.lines
    assert backend.notifications["lead_days"] == 2


# --- Время ------------------------------------------------------------------


@pytest.mark.anyio
async def test_time_menu_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:time"))
    vk_screen = _last(await vk.callback("notif:time"))

    assert tg_screen.lines == vk_screen.lines
    contains(tg_screen, "во сколько присылать", "hh:mm")
    assert "notifications.time.custom" not in tg_screen.actions


@pytest.mark.anyio
async def test_time_preset_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:set_time:20:00"))
    vk_screen = _last(await vk.callback("notif:time_set", time="20:00"))

    assert tg_screen.lines == vk_screen.lines
    assert _tg_toast(tg) == _vk_toast(vk) == "Время сохранено"
    assert backend.notifications["notify_time"] == "20:00"


@pytest.mark.anyio
async def test_custom_time_prompt_and_result_identical(tg, vk, backend):
    tg_prompt = _last(await tg.callback("notif:time_custom"))
    vk_prompt = _last(await vk.callback("notif:time_custom"))

    assert tg_prompt.lines == vk_prompt.lines
    contains(tg_prompt, "во сколько присылать сводку", "hh:mm")

    tg_screen = _last(await tg.message("9:30"))
    vk_screen = _last(await vk.message("9:30"))

    assert tg_screen.lines == vk_screen.lines
    assert backend.notifications["notify_time"] == "09:30"


@pytest.mark.anyio
async def test_custom_time_invalid_input_identical(tg, vk, backend):
    await tg.callback("notif:time_custom")
    await vk.callback("notif:time_custom")

    tg_screen = _last(await tg.message("25:00"))
    vk_screen = _last(await vk.message("25:00"))

    assert tg_screen.lines == vk_screen.lines
    assert "не понял время" in tg_screen.plain.casefold()


# --- Часовой пояс -----------------------------------------------------------


@pytest.mark.anyio
async def test_timezone_menu_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:tz"))
    vk_screen = _last(await vk.callback("notif:tz"))

    assert tg_screen.lines == vk_screen.lines
    contains(tg_screen, "часовой пояс", "выберите свой пояс:")
    for screen in (tg_screen, vk_screen):
        assert "UTC+3 (МСК)" in screen.buttons
        assert "notifications.timezone.set" in screen.actions


@pytest.mark.anyio
async def test_timezone_choice_identical(tg, vk, backend):
    tg_screen = _last(await tg.callback("notif:set_tz:300"))
    vk_screen = _last(await vk.callback("notif:tz_set", minutes=300))

    assert tg_screen.lines == vk_screen.lines
    assert _tg_toast(tg) == _vk_toast(vk) == "Часовой пояс сохранён"
    assert backend.notifications["timezone_offset_minutes"] == 300
    # Ручной пояс включает ручной режим на бэкенде — отдельный флаг не нужен.
    assert backend.notifications["timezone_is_manual"] is True


# --- Ошибки -----------------------------------------------------------------


@pytest.mark.anyio
async def test_notifications_service_error_identical(tg, vk, backend):
    backend.fail("get_notification_settings", 503)

    tg_screen = _last(await tg.message("/notifications"))
    vk_screen = _last(await vk.message("/notifications"))

    assert tg_screen.plain == vk_screen.plain
    assert "сервис временно недоступен" in tg_screen.plain.casefold()


@pytest.mark.anyio
async def test_notifications_unknown_user_is_not_in_group_error(tg, vk, backend):
    """404 — не «вы не в группе», а тот же общий текст, что в TG."""
    backend.fail("get_notification_settings", 404)

    tg_screen = _last(await tg.message("/notifications"))
    vk_screen = _last(await vk.message("/notifications"))

    assert tg_screen.plain == vk_screen.plain
    assert "не в группе" not in vk_screen.plain.casefold()
    assert "что-то пошло не так" in tg_screen.plain.casefold()


@pytest.mark.anyio
async def test_notifications_update_error_identical(tg, vk, backend):
    backend.fail("update_notification_settings", 503)

    await tg.callback("notif:toggle_enabled")
    await vk.callback("notif:toggle")

    assert _tg_toast(tg) == _vk_toast(vk) == "Сервис временно недоступен, попробуйте через минуту."
