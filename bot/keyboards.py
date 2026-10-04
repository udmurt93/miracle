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
