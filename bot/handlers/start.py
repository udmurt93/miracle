"""Онбординг: /start, создание группы, вступление по коду, выход.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.
Вспомогательное форматирование статуса вынесено в `format_group_status`,
чтобы один и тот же текст показывался во всех сценариях.

Шаг 29.8: тексты онбординга и ошибок берутся из `bot_shared.texts`, чтобы
TG и VK не расходились. Старые callback'и (`onboarding:create`,
`onboarding:join`, `cancel`, `leave:*`) остаются рабочими алиасами.
"""

from __future__ import annotations

import httpx
from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import (
    TEXT_EXPECTED_HINT,
    format_group_screen,
    format_group_settings,
    format_group_status,
    format_leave_confirmation,
)
from bot.keyboards import (
    group_keyboard,
    leave_confirmation_keyboard,
    main_menu_keyboard,
    onboarding_create_keyboard,
    onboarding_join_keyboard,
    onboarding_keyboard,
    webapp_keyboard,
)
from bot.states import OnboardingStates
from bot_shared.texts import (
    INVALID_INVITE_CODE_TEXT,
    MENU_HIDDEN_AFTER_LEAVE_TEXT,
    MENU_HINT_TEXT,
    NOT_IN_GROUP_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT,
    ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT,
    ONBOARDING_CREATE_CONFIRM_TEXT,
    ONBOARDING_JOIN_PROMPT_TEXT,
    ONBOARDING_START_TEXT,
    SERVICE_UNAVAILABLE_TEXT,
    api_error_text,
)

router = Router(name="start")

# Префикс deep-link приглашения: t.me/<bot>?start=join_<code>. Старые ссылки
# без префикса тоже поддерживаются.
JOIN_PREFIX = "join_"

# /start поверх незавершённого действия сбрасывает FSM: предупреждаем об этом
# одной строкой в начале ответа, чтобы отмена не была молчаливой.
STATE_CANCELLED_PREFIX = "ℹ️ Незавершённое действие отменено.\n\n"


def _error_text(error: Exception) -> str:
    """Текст ошибки API по статусу; сеть — «сервис недоступен»."""
    if isinstance(error, ApiError):
        return api_error_text(error.status_code)
    return SERVICE_UNAVAILABLE_TEXT


def _parse_invite_arg(raw: str) -> str:
    """Достать код из start-параметра, поддерживая `join_<code>` и `<code>`."""
    code = (raw or "").strip()
    if code.lower().startswith(JOIN_PREFIX):
        code = code[len(JOIN_PREFIX) :]
    return code.strip().upper()


async def _show_status(
    message: Message, status: dict, bot_username: str, prefix: str = ""
) -> None:
    """Статус группы + постоянное нижнее меню (Шаг 19).

    В `/start`, после создания и после вступления inline-кнопки больше не
    нужны: код, ссылка и QR доступны в разделе `👥 Группа`, а нижняя
    клавиатура ведёт во все разделы без слэш-команд.
    """
    await message.answer(
        prefix + format_group_status(status, bot_username),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(),
    )
    # Кнопка Mini App — отдельным сообщением: в одном сообщении Telegram
    # нельзя совместить reply-клавиатуру и inline-кнопку. URL не задан →
    # дополнительного сообщения нет, поведение бота прежнее.
    webapp_markup = webapp_keyboard()
    if webapp_markup is not None:
        await message.answer(
            "📱 Задания, расписание и группа — в приложении Miracle.",
            reply_markup=webapp_markup,
        )


async def _send_onboarding(message: Message, prefix: str = "") -> None:
    await message.answer(
        prefix + ONBOARDING_START_TEXT,
        reply_markup=onboarding_keyboard(),
    )


async def _edit_onboarding(callback: CallbackQuery, prefix: str = "") -> None:
    """Показать `onboarding.start`: те же кнопки, что у нового пользователя."""
    await callback.message.edit_text(
        prefix + ONBOARDING_START_TEXT,
        reply_markup=onboarding_keyboard(),
    )
    await callback.answer()


async def _edit_already_in_group(
    callback: CallbackQuery,
    status: dict,
    bot_username: str,
    *,
    warning: str,
) -> None:
    """Уже в группе: показываем карточку и объясняем, что делать."""
    await callback.message.edit_text(
        warning + "\n\n" + format_group_status(status, bot_username),
        parse_mode="HTML",
    )
    await callback.message.answer(
        MENU_HINT_TEXT, reply_markup=main_menu_keyboard()
    )
    await callback.answer()


@router.message(CommandStart())
async def handle_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    bot_username: str,
) -> None:
    user = message.from_user
    # /start всегда начинает заново. Если в FSM было незавершённое действие,
    # честно предупреждаем об отмене; без состояния ответ прежний байт-в-байт.
    current_state = await state.get_state()
    prefix = STATE_CANCELLED_PREFIX if current_state is not None else ""
    # Регистрация идемпотентна: повторный вызов безопасен.
    await api_client.register_user(user.id, user.full_name)
    await state.clear()

    current = await api_client.get_my_group(user.id)

    if command.args:
        # Deep-link приглашение: join_<code> или старый <code>.
        if current is not None:
            await message.answer(
                prefix + ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT
            )
            await _show_status(message, current, bot_username)
            return
        code = _parse_invite_arg(command.args)
        try:
            status = await api_client.join_group(user.id, user.full_name, code)
        except ApiError as error:
            if error.status_code == 404:
                await message.answer(
                    prefix + INVALID_INVITE_CODE_TEXT,
                    reply_markup=onboarding_keyboard(),
                )
                return
            raise
        await _show_status(message, status, bot_username, prefix)
        return

    if current is not None:
        await _show_status(message, current, bot_username, prefix)
    else:
        await _send_onboarding(message, prefix)


@router.message(Command("join"))
async def handle_join_command(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    bot_username: str,
) -> None:
    """`/join` — алиас кнопки «Войти по коду» (как в VK)."""
    user = message.from_user
    await api_client.register_user(user.id, user.full_name)
    current = await api_client.get_my_group(user.id)
    if current is not None:
        await message.answer(
            ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT
            + "\n\n"
            + format_group_status(current, bot_username),
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(),
        )
        return
    raw = (command.args or "").strip()
    if not raw:
        await state.set_state(OnboardingStates.waiting_for_code)
        await message.answer(
            ONBOARDING_JOIN_PROMPT_TEXT,
            reply_markup=onboarding_join_keyboard(),
        )
        return
    code = _parse_invite_arg(raw)
    try:
        status = await api_client.join_group(user.id, user.full_name, code)
    except ApiError as error:
        if error.status_code == 404:
            await message.answer(
                INVALID_INVITE_CODE_TEXT,
                reply_markup=onboarding_keyboard(),
            )
            return
        raise
    await _show_status(message, status, bot_username)


@router.callback_query(F.data == "onboarding:create")
async def handle_create_start(
    callback: CallbackQuery,
    state: FSMContext,
    bot_username: str,
) -> None:
    """Показать подтверждение создания группы (раздел 10.2)."""
    await state.clear()
    try:
        current = await api_client.get_my_group(callback.from_user.id)
    except (ApiError, httpx.HTTPError) as error:
        await callback.answer(_error_text(error), show_alert=True)
        return

    if current is not None:
        await _edit_already_in_group(
            callback,
            current,
            bot_username,
            warning=ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT,
        )
        return

    await callback.message.edit_text(
        ONBOARDING_CREATE_CONFIRM_TEXT,
        reply_markup=onboarding_create_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "onboarding:create:confirm")
async def handle_create_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    bot_username: str,
) -> None:
    """Создать группу после подтверждения."""
    await state.clear()
    user = callback.from_user
    try:
        status = await api_client.create_group(user.id, user.full_name)
    except ApiError as error:
        if error.status_code == 409:
            # Уже в группе: показываем текущую и поясняем.
            current = await api_client.get_my_group(user.id)
            if current is not None:
                await _edit_already_in_group(
                    callback,
                    current,
                    bot_username,
                    warning=ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT,
                )
                return
        await callback.answer(_error_text(error), show_alert=True)
        return
    except httpx.HTTPError as error:
        await callback.answer(_error_text(error), show_alert=True)
        return

    await callback.message.edit_text(
        format_group_status(status, bot_username),
        parse_mode="HTML",
        reply_markup=group_keyboard(),
    )
    # Инлайн-клавиатура к изменённому сообщению прикрепиться не может: нижнее
    # меню отправляем отдельным сообщением, чтобы разделы были под рукой.
    await callback.message.answer(MENU_HINT_TEXT, reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "onboarding:create:cancel")
async def handle_create_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.clear()
    await _edit_onboarding(callback)


@router.callback_query(F.data == "onboarding:join")
async def handle_join_request(
    callback: CallbackQuery,
    state: FSMContext,
    bot_username: str,
) -> None:
    """Запросить код; если уже в группе — показать карточку и пояснение."""
    try:
        current = await api_client.get_my_group(callback.from_user.id)
    except (ApiError, httpx.HTTPError) as error:
        await callback.answer(_error_text(error), show_alert=True)
        return

    if current is not None:
        await _edit_already_in_group(
            callback,
            current,
            bot_username,
            warning=ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT,
        )
        return

    await state.set_state(OnboardingStates.waiting_for_code)
    await callback.message.edit_text(
        ONBOARDING_JOIN_PROMPT_TEXT,
        reply_markup=onboarding_join_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "onboarding:join:cancel")
async def handle_join_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.clear()
    await _edit_onboarding(callback)


@router.callback_query(F.data == "cancel")
async def handle_legacy_cancel(
    callback: CallbackQuery, state: FSMContext
) -> None:
    """Старый callback `cancel` из VK-клавиатур — алиас отмены онбординга."""
    await state.clear()
    await _edit_onboarding(callback)


@router.message(OnboardingStates.waiting_for_code, F.text)
async def handle_invite_code(
    message: Message,
    state: FSMContext,
    bot_username: str,
) -> None:
    user = message.from_user
    code = (message.text or "").strip().upper()
    try:
        status = await api_client.join_group(user.id, user.full_name, code)
    except ApiError as error:
        if error.status_code == 404:
            # Остаёмся в том же состоянии: пользователь может повторить ввод.
            await message.answer(
                INVALID_INVITE_CODE_TEXT,
                reply_markup=onboarding_join_keyboard(),
            )
            return
        await message.answer(
            _error_text(error),
            reply_markup=onboarding_join_keyboard(),
        )
        return
    except httpx.HTTPError as error:
        await message.answer(
            _error_text(error),
            reply_markup=onboarding_join_keyboard(),
        )
        return

    await state.clear()
    await _show_status(message, status, bot_username)


@router.message(OnboardingStates.waiting_for_code, ~F.text)
async def handle_invite_code_media(message: Message) -> None:
    """Медиа вместо кода приглашения: просим текст, состояние сохраняем."""
    await message.answer(TEXT_EXPECTED_HINT)


@router.message(Command("leave"))
async def handle_leave(message: Message, state: FSMContext) -> None:
    await state.clear()
    current = await api_client.get_my_group(message.from_user.id)
    if current is None:
        await message.answer(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        return
    await message.answer(
        format_leave_confirmation(current),
        parse_mode="HTML",
        reply_markup=leave_confirmation_keyboard(),
    )


@router.callback_query(F.data == "leave:confirm")
async def handle_leave_confirm(callback: CallbackQuery) -> None:
    left = await api_client.leave_group(callback.from_user.id)
    if left:
        # После выхода — onboarding.start: те же кнопки, что у нового пользователя.
        await callback.message.edit_text(
            ONBOARDING_START_TEXT,
            reply_markup=onboarding_keyboard(),
        )
        # Нижнее меню относится к разделу «в группе»: после выхода его надо
        # убрать, иначе кнопки будут вести в пустоту до следующего /start.
        await callback.message.answer(
            MENU_HIDDEN_AFTER_LEAVE_TEXT, reply_markup=ReplyKeyboardRemove()
        )
    else:
        await callback.message.edit_text(
            NOT_IN_GROUP_TEXT,
            reply_markup=onboarding_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data == "leave:cancel")
async def handle_leave_cancel(
    callback: CallbackQuery, bot_username: str
) -> None:
    """«Отмена» возвращает на исходный экран: карточку или настройки владельца."""
    status = await api_client.get_my_group(callback.from_user.id)
    if status is None:
        await _edit_onboarding(callback)
        return

    members = await api_client.list_members(callback.from_user.id)
    if status.get("is_owner"):
        text, keyboard, _, _ = format_group_settings(
            members or [], status.get("posting_policy", "")
        )
    else:
        text, keyboard = format_group_screen(
            status, members or [], bot_username
        )
    await callback.message.edit_text(
        text, parse_mode="HTML", reply_markup=keyboard
    )
    await callback.answer()
