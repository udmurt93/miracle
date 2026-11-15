"""Инлайн-клавиатуры бота."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.formatting import WEEKDAY_SHORT_NAMES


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


def schedule_weekday_keyboard() -> InlineKeyboardMarkup:
    """Выбор дня недели при добавлении предмета в расписание.

    `callback_data` несёт номер дня в той же нумерации, что `weekday` бэкенда:
    0 = понедельник … 6 = воскресенье.
    """
    rows: list[list[InlineKeyboardButton]] = []
    for index, short_name in enumerate(WEEKDAY_SHORT_NAMES):
        if index % 4 == 0:
            rows.append([])
        rows[-1].append(
            InlineKeyboardButton(
                text=short_name,
                callback_data=f"sched_day:{index}",
            )
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="❌ Отмена",
                callback_data="sched_add:cancel",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_cancel_keyboard() -> InlineKeyboardMarkup:
    """Единственная кнопка «Отмена» — пока ждём название предмета."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="sched_add:cancel",
                )
            ]
        ]
    )


def schedule_parity_keyboard() -> InlineKeyboardMarkup:
    """Выбор чётности идущей недели при включении режима «две недели».

    Бэкенду нужна точка отсчёта: без неё он не знает, какая неделя сейчас
    нечётная, и отвечает 400.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="1️⃣ Нечётная",
                    callback_data="sched_parity:odd",
                )
            ],
            [
                InlineKeyboardButton(
                    text="2️⃣ Чётная",
                    callback_data="sched_parity:even",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="sched_add:cancel",
                )
            ],
        ]
    )


def schedule_week_type_keyboard() -> InlineKeyboardMarkup:
    """Выбор типа недели для нового слота в режиме «две недели».

    Значения совпадают с `week_type` бэкенда; `every` — пара каждую неделю.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Каждую неделю",
                    callback_data="sched_wtype:every",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Только нечётная",
                    callback_data="sched_wtype:odd",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Только чётная",
                    callback_data="sched_wtype:even",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="sched_add:cancel",
                )
            ],
        ]
    )


def search_cancel_keyboard() -> InlineKeyboardMarkup:
    """Единственная кнопка «Отмена» — пока ждём поисковый запрос."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="search:cancel",
                )
            ]
        ]
    )
