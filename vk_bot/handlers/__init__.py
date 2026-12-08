"""Диспетчер VK-бота: сообщения и callback-нажатия.

Порядок как у Telegram-бота: сначала команды и нижнее меню, затем активные
FSM-состояния, затем заглушки разделов. Хэндлеры лежат по модулям — в Шаге
27.4 достаточно заменить заглушки `homework`, `schedule`, `notifications`.
"""

from __future__ import annotations

from vk_bot import formatting
from vk_bot.handlers import groups, homework, notifications, schedule, start
from vk_bot.keyboards import (
    BTN_ADD_HOMEWORK,
    BTN_GROUP,
    BTN_HOMEWORK,
    BTN_NOTIFICATIONS,
    BTN_SCHEDULE,
    BTN_SEARCH,
    MAIN_MENU_BUTTONS,
)

_START_TEXTS = {"/start", "start", "начать"}
_HELP_TEXTS = {"/help", "help", "помощь"}
_CANCEL_TEXTS = {"/cancel", "cancel", "отмена"}


async def dispatch_message(bot, message) -> None:
    text = (message.text or "").strip()
    command = message.payload.get("command") if message.payload else None

    if command == "start":
        await start.handle_start(bot, message)
        return
    if command == "cancel":
        await start.handle_cancel(bot, message)
        return

    lowered = text.casefold()
    if lowered in _START_TEXTS:
        await start.handle_start(bot, message)
        return
    if lowered in _HELP_TEXTS:
        await start.handle_help(bot, message)
        return
    if lowered in _CANCEL_TEXTS:
        await start.handle_cancel(bot, message)
        return
    if lowered == "/join" or lowered.startswith("/join "):
        args = text[len("/join") :].strip()
        await start.handle_join_command(bot, message, args)
        return
    if lowered in ("/group", "/members"):
        await (
            groups.handle_members(bot, message)
            if lowered == "/members"
            else groups.handle_group(bot, message)
        )
        return
    if lowered == "/leave":
        await groups.handle_leave_command(bot, message)
        return
    if lowered in ("/schedule",):
        await schedule.handle_schedule(bot, message)
        return
    if lowered in ("/notifications",):
        await notifications.handle_notifications(bot, message)
        return
    if lowered in ("/list", "/search"):
        await homework.handle_homework(bot, message)
        return
    if lowered in ("/add",):
        await homework.handle_add_homework(bot, message)
        return

    # Кнопки нижнего меню сбрасывают FSM — как в Telegram-боте.
    if text in MAIN_MENU_BUTTONS:
        bot.fsm.clear(message.user_id)
        if text == BTN_GROUP:
            await groups.handle_group(bot, message)
        elif text == BTN_HOMEWORK:
            await homework.handle_homework(bot, message)
        elif text == BTN_ADD_HOMEWORK:
            await homework.handle_add_homework(bot, message)
        elif text == BTN_SCHEDULE:
            await schedule.handle_schedule(bot, message)
        elif text == BTN_NOTIFICATIONS:
            await notifications.handle_notifications(bot, message)
        else:  # BTN_SEARCH
            await bot.send_main_menu(
                message.peer_id, formatting.section_stub(BTN_SEARCH)
            )
        return

    # Активный FSM: любой не-командный текст — ввод текущего шага.
    state = bot.fsm.get_state(message.user_id)
    if state == start.STATE_GROUP_NAME:
        await start.handle_group_name(bot, message)
        return
    if state == start.STATE_INVITE_CODE:
        await start.handle_invite_code(bot, message)
        return

    await bot.send_main_menu(message.peer_id, formatting.HELP_TEXT)


async def _section_stub(bot, callback, title: str) -> dict | None:
    await bot.send_main_menu(callback.peer_id, formatting.section_stub(title))
    return None


async def dispatch_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")

    if command == "start":
        await start.handle_start(bot, callback)
        return None
    if command == "cancel":
        return await start.handle_cancel_callback(bot, callback)
    if command == "onboarding:create":
        return await start.handle_onboarding_create(bot, callback)
    if command == "onboarding:join":
        return await start.handle_onboarding_join(bot, callback)
    if command == "group:qr":
        return await groups.handle_group_qr(bot, callback)
    if command == "group:regen":
        return await groups.handle_group_regenerate(bot, callback)
    if command == "group:settings":
        return await groups.handle_group_settings(bot, callback)
    if command == "group:back":
        return await groups.handle_group_back(bot, callback)
    if command == "group:leave":
        return await groups.handle_group_leave_prompt(bot, callback)
    if command == "leave:confirm":
        return await groups.handle_leave_confirm(bot, callback)
    if command == "leave:cancel":
        return await groups.handle_leave_cancel(bot, callback)
    if command == "settings:policy":
        return await groups.handle_settings_policy(bot, callback)
    if command == "settings:perm":
        return await groups.handle_settings_permission(bot, callback)
    if command == "section:homework":
        return await _section_stub(bot, callback, BTN_HOMEWORK)
    if command == "section:schedule":
        return await _section_stub(bot, callback, BTN_SCHEDULE)
    if command == "section:notifications":
        return await _section_stub(bot, callback, BTN_NOTIFICATIONS)

    return None


__all__ = ["dispatch_callback", "dispatch_message"]
