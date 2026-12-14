"""Экран «👥 Группа»: приглашение, состав и отдельные настройки (Шаг 19).

Три способа пригласить участника живут на одном экране:
- код (`invite_code`, виден в тексте),
- deep-link `https://t.me/<bot>?start=join_<code>`,
- QR-код этой же ссылки (PNG приходит из бэкенда).

Основной экран (`/group`, кнопка `👥 Группа`) остаётся информационным: код,
ссылка, политика публикации и состав группы с пометками ролей. Управление
правами вынесено в `⚙️ Настройки группы` (`grp:settings`, только владелец),
чтобы список участников не превращался в стену кнопок. `/members` со своей
механикой `perm:`/`policy:` остаётся рабочим алиасом.
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    format_group_qr_caption,
    format_group_screen,
    format_group_settings,
    format_leave_confirmation,
    format_owner_confirmation,
    format_owner_selection,
)
from bot.keyboards import leave_confirmation_keyboard, onboarding_keyboard
from bot_shared.texts import (
    GENERIC_ERROR_TEXT,
    NOT_IN_GROUP_TEXT,
    OWNER_ONLY_TEXT,
    SERVICE_UNAVAILABLE_TEXT,
    api_error_text,
)

logger = logging.getLogger("miracle.bot.groups")

router = Router(name="groups")

PERMISSION_GRANTED_TEXT = "Владелец разрешил вам вести ДЗ группы"
PERMISSION_CHANGED_TEXT = "Право обновлено"
POLICY_CHANGED_TEXT = "Права обновлены"


def _error_text(error: ApiError) -> str:
    return api_error_text(error.status_code)


async def _load_screen(
    telegram_user_id: int, bot_username: str
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Собрать объединённый экран группы; None — пользователь не в группе.

    `ApiError`/сетевые ошибки пробрасываются наружу: каждый хендлер показывает
    их по-своему (сообщением или алертом).
    """
    status = await api_client.get_my_group(telegram_user_id)
    if status is None:
        return None
    members = await api_client.list_members(telegram_user_id)
    return format_group_screen(status, members or [], bot_username)


async def _load_settings(
    telegram_user_id: int,
) -> tuple[dict, list[dict]] | None:
    """Данные для экрана настроек: статус группы и её участники."""
    status = await api_client.get_my_group(telegram_user_id)
    if status is None:
        return None
    members = await api_client.list_members(telegram_user_id)
    return status, members or []


async def _edit(
    callback: CallbackQuery, text: str, keyboard: InlineKeyboardMarkup
) -> None:
    """Перерисовать сообщение, не падая на идентичном тексте."""
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error):
            raise


async def _notify_permission_granted(
    callback: CallbackQuery, telegram_user_id: int
) -> None:
    """Сообщить участнику о выданном праве; ошибки отправки не критичны."""
    try:
        await callback.bot.send_message(telegram_user_id, PERMISSION_GRANTED_TEXT)
    except TelegramAPIError as error:
        logger.info("Cannot notify user %s: %s", telegram_user_id, error)


@router.message(Command("group"))
async def handle_group(message: Message, bot_username: str) -> None:
    """Показать объединённый экран группы: приглашение + участники."""
    try:
        rendered = await _load_screen(message.from_user.id, bot_username)
    except ApiError as error:
        logger.warning("Backend returned %s on /group: %s", error.status_code, error.detail)
        await message.answer(_error_text(error))
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on /group: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if rendered is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return

    text, keyboard = rendered
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.callback_query(F.data == "grp:back")
async def handle_group_back(callback: CallbackQuery, bot_username: str) -> None:
    """Вернуться с настроек к объединённому экрану группы."""
    await callback.answer()
    try:
        rendered = await _load_screen(callback.from_user.id, bot_username)
    except ApiError as error:
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on grp:back: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if rendered is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    await _edit(callback, *rendered)


@router.callback_query(F.data.startswith("grp:settings"))
async def handle_group_settings(callback: CallbackQuery, state: FSMContext) -> None:
    """Открыть «⚙️ Настройки группы»: только владельцу."""
    await state.clear()
    try:
        loaded = await _load_settings(callback.from_user.id)
    except ApiError as error:
        logger.warning(
            "Backend returned %s on grp:settings: %s", error.status_code, error.detail
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on grp:settings: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if loaded is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    status, members = loaded
    if not status.get("is_owner"):
        # Кнопки у участника нет, но нажатие могло остаться в истории чата.
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    parts = callback.data.split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    text, keyboard, _, _ = format_group_settings(
        members, status.get("posting_policy", ""), page=page
    )
    await _edit(callback, text, keyboard)
    await callback.answer()


async def _refresh_settings(
    callback: CallbackQuery, toast: str | None, page: int = 0
) -> None:
    """Перечитать участников и перерисовать экран настроек."""
    try:
        loaded = await _load_settings(callback.from_user.id)
    except ApiError as error:
        logger.warning(
            "Backend returned %s on settings refresh: %s",
            error.status_code,
            error.detail,
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on settings refresh: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if loaded is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    status, members = loaded
    if toast is not None:
        await callback.answer(toast)
    else:
        await callback.answer()
    text, keyboard, _, _ = format_group_settings(
        members, status.get("posting_policy", ""), page=page
    )
    await _edit(callback, text, keyboard)


@router.callback_query(F.data.startswith("sperm:"))
async def handle_settings_permission(callback: CallbackQuery) -> None:
    """Выдать/снять право публикации участнику из экрана настроек."""
    parts = callback.data.split(":")
    if len(parts) < 3:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    _, raw_user_id, raw_value = parts[:3]
    page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    target_id = int(raw_user_id)
    can_post = raw_value == "1"

    try:
        await api_client.set_member_permission(
            callback.from_user.id, target_id, can_post
        )
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning(
            "Backend returned %s on set_member_permission: %s",
            error.status_code,
            error.detail,
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_member_permission: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if can_post:
        await _notify_permission_granted(callback, target_id)

    await _refresh_settings(callback, PERMISSION_CHANGED_TEXT, page=page)


@router.callback_query(F.data.startswith("spolicy:"))
async def handle_settings_policy(callback: CallbackQuery) -> None:
    """Сменить политику публикации для новых участников из настроек."""
    parts = callback.data.split(":")
    policy = parts[1] if len(parts) > 1 else ""
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

    try:
        await api_client.set_policy(callback.from_user.id, policy)
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning(
            "Backend returned %s on set_policy: %s", error.status_code, error.detail
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on set_policy: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    await _refresh_settings(
        callback,
        (
            "Права выданы всем участникам"
            if policy == "everyone"
            else "Права забраны у всех участников"
        ),
        page=page,
    )


@router.callback_query(F.data.startswith("sowner:"))
async def handle_settings_owner(
    callback: CallbackQuery, bot_username: str
) -> None:
    """Передача владения: список участников → подтверждение → передача."""
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    page = int(parts[-1]) if parts[-1].isdigit() else 0

    try:
        loaded = await _load_settings(callback.from_user.id)
    except ApiError as error:
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on sowner: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if loaded is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return
    status, members = loaded
    if not status.get("is_owner"):
        await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
        return

    if action == "list":
        text, keyboard = format_owner_selection(members, page=page)
        await _edit(callback, text, keyboard)
        await callback.answer()
        return

    if len(parts) < 5:
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return
    platform_code, raw_user_id = parts[2], parts[3]
    target_platform = "telegram" if platform_code == "t" else "vk"
    target_id = int(raw_user_id)

    member = next(
        (
            item
            for item in members
            if (
                item.get("telegram_user_id")
                if platform_code == "t"
                else item.get("vk_user_id")
            )
            == target_id
        ),
        None,
    )
    if member is None:
        await callback.answer("Участник не найден", show_alert=True)
        return

    if action == "pick":
        text, keyboard = format_owner_confirmation(member, page=page)
        await _edit(callback, text, keyboard)
        await callback.answer()
        return

    if action != "yes":
        await callback.answer(GENERIC_ERROR_TEXT, show_alert=True)
        return

    try:
        await api_client.transfer_owner(
            callback.from_user.id,
            target_id,
            target_platform=target_platform,
        )
    except ApiError as error:
        if error.status_code == 403:
            await callback.answer(OWNER_ONLY_TEXT, show_alert=True)
            return
        logger.warning(
            "Backend returned %s on transfer_owner: %s",
            error.status_code,
            error.detail,
        )
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on transfer_owner: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    try:
        rendered = await _load_screen(callback.from_user.id, bot_username)
    except (ApiError, httpx.HTTPError) as error:
        logger.warning("Cannot refresh group after transfer: %s", error)
        await callback.answer("Владение передано", show_alert=True)
        return
    if rendered is None:
        await callback.answer("Владение передано", show_alert=True)
        return
    await _edit(callback, *rendered)
    await callback.answer("Владение передано")


@router.callback_query(F.data == "grp:leave")
async def handle_group_leave_prompt(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Спросить подтверждение выхода прямо с экрана группы."""
    await state.clear()
    try:
        status = await api_client.get_my_group(callback.from_user.id)
    except ApiError as error:
        await callback.answer(_error_text(error), show_alert=True)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on grp:leave: %s", error)
        await callback.answer(SERVICE_UNAVAILABLE_TEXT, show_alert=True)
        return

    if status is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    await callback.message.answer(
        format_leave_confirmation(status),
        parse_mode="HTML",
        reply_markup=leave_confirmation_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "grp:qr")
async def handle_group_qr(callback: CallbackQuery, bot_username: str) -> None:
    """Отправить PNG QR-кода приглашения с подписью (код + ссылка)."""
    status = await api_client.get_my_group(callback.from_user.id)
    if status is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    try:
        qr_png = await api_client.get_group_qr(callback.from_user.id)
    except ApiError as error:
        logger.warning("Failed to get group QR: %s", error)
        await callback.answer(_error_text(error), show_alert=True)
        return

    if qr_png is None:
        await callback.answer(NOT_IN_GROUP_TEXT, show_alert=True)
        return

    await callback.message.answer_photo(
        BufferedInputFile(qr_png, filename="invite-qr.png"),
        caption=format_group_qr_caption(status, bot_username),
        parse_mode="HTML",
    )
    await callback.answer()
