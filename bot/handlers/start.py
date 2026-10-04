"""Онбординг: /start, создание группы, вступление по коду, выход.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.
Вспомогательное форматирование статуса вынесено в `format_group_status`,
чтобы один и тот же текст показывался во всех сценариях.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import api_client
from bot.api_client import ApiError
from bot.keyboards import leave_confirmation_keyboard, onboarding_keyboard
from bot.states import OnboardingStates

router = Router(name="start")


def format_group_status(status: dict, bot_username: str) -> str:
    """Отформатировать статус группы для пользователя.

    `status` — ответ бэкенда (GroupStatusOut): invite_code, posting_policy,
    is_owner, can_post. `bot_username` нужен для готовой deep-link ссылки,
    чтобы староста мог сразу поделиться приглашением.
    """
    role = "владелец" if status["is_owner"] else "участник"
    policy = (
        "публиковать могут все участники"
        if status["posting_policy"] == "everyone"
        else "публикует только владелец"
    )
    can_post = "да" if status["can_post"] else "нет"
    link = f"https://t.me/{bot_username}?start={status['invite_code']}"

    return (
        "Ваша группа\n"
        f"Код приглашения: <code>{status['invite_code']}</code>\n"
        f"Ваша роль: {role}\n"
        f"Политика публикации: {policy}\n"
        f"Можете публиковать ДЗ: {can_post}\n\n"
        f"Ссылка-приглашение: {link}"
    )


async def _show_status(message: Message, status: dict, bot_username: str) -> None:
    await message.answer(format_group_status(status, bot_username), parse_mode="HTML")


async def _send_onboarding(message: Message) -> None:
    await message.answer(
        "У вас ещё нет группы. Создайте свою или присоединитесь по коду.",
        reply_markup=onboarding_keyboard(),
    )


@router.message(CommandStart())
async def handle_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    bot_username: str,
) -> None:
    user = message.from_user
    # Регистрация идемпотентна: повторный вызов безопасен.
    await api_client.register_user(user.id, user.full_name)
    await state.clear()

    current = await api_client.get_my_group(user.id)

    if command.args:
        # Deep-link приглашение. Если юзер уже в группе — код игнорируем.
        if current is not None:
            await _show_status(message, current, bot_username)
            return
        code = command.args.strip().upper()
        try:
            status = await api_client.join_group(user.id, user.full_name, code)
        except ApiError as error:
            if error.status_code == 404:
                await message.answer(
                    "Код приглашения не найден — возможно, он устарел.",
                    reply_markup=onboarding_keyboard(),
                )
                return
            raise
        await _show_status(message, status, bot_username)
        return

    if current is not None:
        await _show_status(message, current, bot_username)
    else:
        await _send_onboarding(message)


@router.callback_query(F.data == "onboarding:create")
async def handle_create_group(
    callback: CallbackQuery,
    bot_username: str,
) -> None:
    user = callback.from_user
    try:
        status = await api_client.create_group(user.id, user.full_name)
    except ApiError as error:
        if error.status_code == 409:
            # Уже в группе: показываем текущую и поясняем.
            current = await api_client.get_my_group(user.id)
            if current is not None:
                text = (
                    "Вы уже состоите в группе — создать новую нельзя.\n\n"
                    + format_group_status(current, bot_username)
                )
                await callback.message.edit_text(text, parse_mode="HTML")
                await callback.answer()
                return
        await callback.answer(str(error.detail), show_alert=True)
        return

    await callback.message.edit_text(
        format_group_status(status, bot_username), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "onboarding:join")
async def handle_join_request(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(OnboardingStates.waiting_for_code)
    await callback.message.edit_text("Пришлите код приглашения текстом.")
    await callback.answer()


@router.message(OnboardingStates.waiting_for_code)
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
                "Код не найден. Попробуйте ещё раз или отправьте /start заново."
            )
            return
        raise

    await state.clear()
    await _show_status(message, status, bot_username)


@router.message(Command("leave"))
async def handle_leave(message: Message, state: FSMContext) -> None:
    await state.clear()
    current = await api_client.get_my_group(message.from_user.id)
    if current is None:
        await message.answer("Вы не в группе.")
        return
    await message.answer(
        f"Выйти из группы {current['invite_code']}?",
        reply_markup=leave_confirmation_keyboard(),
    )


@router.callback_query(F.data == "leave:confirm")
async def handle_leave_confirm(callback: CallbackQuery) -> None:
    left = await api_client.leave_group(callback.from_user.id)
    if left:
        await callback.message.edit_text("Вы вышли из группы.")
    else:
        await callback.message.edit_text("Вы не в группе.")
    await callback.answer()


@router.callback_query(F.data == "leave:cancel")
async def handle_leave_cancel(callback: CallbackQuery) -> None:
    await callback.message.edit_text("Выход отменён.")
    await callback.answer()
