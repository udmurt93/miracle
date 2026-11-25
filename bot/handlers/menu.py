"""Постоянное нижнее меню: кнопки вместо слэш-команд (Шаг 19).

Роутер подключается раньше всех остальных и ловит тексты кнопок из любого
FSM-состояния (`StateFilter("*")`): нажатие раздела всегда сбрасывает
незавершённый диалог (черновик ДЗ, добавление пары, ввод кода) и открывает
ровно тот экран, что и соответствующая команда. Это же гарантирует, что
«📋 Задания» никогда не станет текстом нового домашнего задания.

Сами разделы живут в своих хендлерах: меню только сбрасывает состояние и
вызывает их публичные входные функции, чтобы поведение кнопки и `/команды`
не разъезжалось.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.handlers import groups as groups_handlers
from bot.handlers import homework as homework_handlers
from bot.handlers import schedule as schedule_handlers
from bot.keyboards import (
    BTN_GROUP,
    BTN_HOMEWORK,
    BTN_SCHEDULE,
    BTN_SEARCH,
    MAIN_MENU_BUTTONS,
)

router = Router(name="menu")


def _menu_filter(button_text: str):
    """Фильтры кнопки меню: приватный чат, точный текст, любое состояние."""
    return (
        F.chat.type == ChatType.PRIVATE,
        F.text == button_text,
        StateFilter("*"),
    )


@router.message(*_menu_filter(BTN_HOMEWORK))
async def handle_menu_homework(message: Message, state: FSMContext) -> None:
    """📋 Задания — список по срочности, как `/list`."""
    await state.clear()
    await homework_handlers.handle_list(message)


@router.message(*_menu_filter(BTN_SCHEDULE))
async def handle_menu_schedule(message: Message, state: FSMContext) -> None:
    """📅 Расписание — экран «Сегодня», как `/schedule`."""
    await schedule_handlers.handle_schedule(message, state)


@router.message(*_menu_filter(BTN_SEARCH))
async def handle_menu_search(message: Message, state: FSMContext) -> None:
    """🔍 Поиск — ждём запрос текстом, как `/search` без аргумента."""
    await state.clear()
    await homework_handlers.start_search_prompt(message, state)


@router.message(*_menu_filter(BTN_GROUP))
async def handle_menu_group(
    message: Message, state: FSMContext, bot_username: str
) -> None:
    """👥 Группа — объединённый экран группы, как `/group`."""
    await state.clear()
    await groups_handlers.handle_group(message, bot_username)


__all__ = ["router", "MAIN_MENU_BUTTONS"]
