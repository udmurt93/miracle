"""Диспетчер VK-бота: сообщения и callback-нажатия.

Порядок как у Telegram-бота: сначала команды и нижнее меню, затем активные
FSM-состояния, затем медиа-шаги (фото/файлы), затем заглушки оставшихся
разделов. Хэндлеры лежат по модулям — `homework`, `schedule`, `notifications`,
`groups`, `start`.
"""

from __future__ import annotations

from vk_bot import formatting, media
from vk_bot.handlers import (
    groups,
    homework,
    members,
    notifications,
    schedule,
    start,
)
from vk_bot.keyboards import (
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
_UNEXPECTED_MEDIA_TEXT = (
    "Фото и файлы принимаются только во время добавления задания или импорта "
    "расписания. Начните действие заново."
)


async def dispatch_message(bot, message) -> None:
    # Ссылка-приглашение `vk.com/write-...?ref=join_<code>`: вступаем сразу,
    # не дожидаясь команды. Если юзер уже в группе, обрабатываем как обычно.
    if await start.handle_invite_ref(bot, message):
        return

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
    if lowered == "/group":
        await groups.handle_group(bot, message)
        return
    if lowered == "/members":
        await members.handle_members(bot, message)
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
    if lowered == "/search" or lowered.startswith("/search "):
        query = text[len("/search") :].strip()
        await homework.handle_search(bot, message, query or None)
        return
    if lowered in ("/list",):
        await homework.handle_homework(bot, message)
        return

    # Кнопки нижнего меню сбрасывают FSM — как в Telegram-боте.
    # «Уведомления» скрыта из меню, но старые клавиатуры в чатах продолжают
    # работать.
    if text in MAIN_MENU_BUTTONS or text == BTN_NOTIFICATIONS:
        bot.fsm.clear(message.user_id)
        if text == BTN_GROUP:
            await groups.handle_group(bot, message)
        elif text == BTN_HOMEWORK:
            await homework.handle_homework(bot, message)
        elif text == BTN_SCHEDULE:
            await schedule.handle_schedule(bot, message)
        elif text == BTN_NOTIFICATIONS:
            await notifications.handle_notifications(bot, message)
        else:  # BTN_SEARCH
            await homework.handle_search(bot, message)
        return

    # Активный FSM: любой не-командный текст — ввод текущего шага.
    state = bot.fsm.get_state(message.user_id)
    if state == start.STATE_INVITE_CODE:
        await start.handle_invite_code(bot, message)
        return

    if media.has_attachment(message.raw):
        if await homework.handle_state_media(bot, message):
            return
        if await schedule.handle_state_media(bot, message):
            return
        if await notifications.handle_state_media(bot, message):
            return
        if await homework.handle_free_media(bot, message):
            return
        await bot.send_main_menu(message.peer_id, _UNEXPECTED_MEDIA_TEXT)
        return

    if await homework.handle_state_text(bot, message):
        return
    if await schedule.handle_state_text(bot, message):
        return
    if await notifications.handle_state_text(bot, message):
        return

    # Любой свободный текст вне FSM — новое задание, как в TG.
    if await homework.handle_free_text(bot, message):
        return

    await bot.send_main_menu(message.peer_id, formatting.HELP_TEXT)


async def dispatch_callback(bot, callback) -> dict | None:
    command = str(callback.payload.get("command") or "")

    if command == "start":
        await start.handle_start(bot, callback)
        return None
    if command == "cancel":
        return await start.handle_cancel_callback(bot, callback)
    if command == "onboarding:create":
        return await start.handle_onboarding_create_start(bot, callback)
    if command == "onboarding:create:confirm":
        return await start.handle_onboarding_create_confirm(bot, callback)
    if command == "onboarding:create:cancel":
        return await start.handle_onboarding_create_cancel(bot, callback)
    if command == "onboarding:join":
        return await start.handle_onboarding_join(bot, callback)
    if command == "onboarding:join:cancel":
        return await start.handle_onboarding_join_cancel(bot, callback)
    if command == "group:qr":
        return await groups.handle_group_qr(bot, callback)
    if command == "group:members":
        return await members.handle_members_callback(bot, callback)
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
    if command == "members:policy":
        return await members.handle_members_policy(bot, callback)
    if command == "members:perm":
        return await members.handle_members_permission(bot, callback)
    if command == "members:kick":
        return await members.handle_members_kick(bot, callback)
    if command == "members:kick_confirm":
        return await members.handle_members_kick_confirm(bot, callback)
    if command == "settings:owner":
        return await groups.handle_settings_owner(bot, callback)
    if command == "settings:owner_pick":
        return await groups.handle_settings_owner_pick(bot, callback)
    if command == "settings:owner_confirm":
        return await groups.handle_settings_owner_confirm(bot, callback)

    if command.startswith("hw:"):
        return await homework.handle_callback(bot, callback)
    if command.startswith("homework.add."):
        return await homework.handle_callback(bot, callback)
    if command.startswith("homework.edit."):
        return await homework.handle_callback(bot, callback)
    if command.startswith("search:"):
        return await homework.handle_callback(bot, callback)
    if command.startswith("sched:"):
        return await schedule.handle_callback(bot, callback)
    if command.startswith("notif:"):
        return await notifications.handle_callback(bot, callback)

    if command == "section:homework":
        await homework.handle_homework(bot, callback)
        return None
    if command == "section:schedule":
        await schedule.handle_schedule(bot, callback)
        return None
    if command == "section:notifications":
        await notifications.handle_notifications(bot, callback)
        return None

    return None


__all__ = ["dispatch_callback", "dispatch_message"]
