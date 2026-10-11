"""Инлайн-клавиатуры бота."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def onboarding_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура онбординга: создать группу или присоединиться по коду."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Создать группу",
                    callback_data="onboarding:create",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Присоединиться по коду",
                    callback_data="onboarding:join",
                )
            ],
        ]
    )


def leave_confirmation_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура подтверждения выхода из группы."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, выйти",
                    callback_data="leave:confirm",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data="leave:cancel",
                ),
            ]
        ]
    )


def homework_confirmation_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура подтверждения черновика ДЗ."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Всё верно", callback_data="hw:confirm"),
                InlineKeyboardButton(text="❌ Отменить", callback_data="hw:cancel"),
            ],
            [
                InlineKeyboardButton(text="🔄 Уточнить", callback_data="hw:clarify"),
            ],
        ]
    )


def empty_keyboard() -> InlineKeyboardMarkup:
    """Пустая клавиатура: явно убирает инлайн-кнопки у сообщения.

    Просто не передать `reply_markup` нельзя: aiogram выбрасывает falsy-поля из
    запроса, и Telegram сохраняет прежнюю клавиатуру — кнопки подтверждения
    остались бы висеть на уже обработанном черновике.
    """
    return InlineKeyboardMarkup(inline_keyboard=[])
