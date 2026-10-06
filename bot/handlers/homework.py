"""Приём домашних заданий текстом и просмотр списка.

Хендлеры не ходят в бэкенд напрямую — только через `bot.api_client`.
Текст принимается лишь в приватном чате и только вне FSM-состояний
(`StateFilter(None)`), чтобы не перехватывать ввод инвайт-кода из
онбординга (`OnboardingStates.waiting_for_code`).
"""

from __future__ import annotations

import logging

import httpx
from aiogram import F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.types import CallbackQuery, Message

from bot import api_client
from bot.api_client import ApiError
from bot.formatting import format_deadline, format_homework_list
from bot.keyboards import onboarding_keyboard

logger = logging.getLogger("miracle.bot.homework")

router = Router(name="homework")

SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."


async def _is_not_command(message: Message) -> bool:
    """Пропустить дальше только свободный текст, а не команду (/list, /start)."""
    text = (message.text or "").lstrip()
    return not text.startswith("/")


def _describe(result: dict) -> str:
    """Короткое описание задания в формате «[предмет] описание»."""
    subject = result.get("subject")
    description = result.get("description") or ""
    if subject:
        return f"[{subject}] {description}".strip()
    return description


def _format_posting_result(result: dict) -> str:
    """Собрать ответ пользователю по результату публикации ДЗ."""
    if result.get("needs_clarification"):
        question = result.get("clarification_question") or "не указан предмет"
        return (
            f"Не понял, к какому предмету это относится: {question}. "
            "Задание сохранено без предмета, напишите его заново с предметом."
        )
    if result.get("is_duplicate"):
        return f"Похоже, это уже было: {_describe(result)}"

    deadline = format_deadline(result.get("deadline"))
    suffix = "Срок не указан" if deadline is None else f"Срок: {deadline}"
    return f"Записал: {_describe(result)}. {suffix}"


async def _handle_api_error(message: Message, error: ApiError) -> None:
    """Показать пользователю понятный текст по HTTP-статусу бэкенда."""
    if error.status_code == 404:
        await message.answer("Сначала нажмите /start")
    elif error.status_code == 400:
        await message.answer(
            "Вы ещё не в группе.",
            reply_markup=onboarding_keyboard(),
        )
    elif error.status_code == 403:
        await message.answer(
            "У вас нет права добавлять задания. "
            "Попросите владельца группы выдать его."
        )
    elif error.status_code >= 500:
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
    else:
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await message.answer(GENERIC_ERROR_TEXT)


@router.message(Command("list"))
async def handle_list(message: Message) -> None:
    """Показать отсортированный список ДЗ группы (по предметам)."""
    try:
        items = await api_client.list_homework(message.from_user.id)
    except ApiError as error:
        await _handle_api_error(message, error)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on list_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return

    if items is None:
        await message.answer(
            "Вы ещё не в группе.",
            reply_markup=onboarding_keyboard(),
        )
        return

    text, keyboard = format_homework_list(items, message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.message(F.chat.type == ChatType.PRIVATE, StateFilter(None), F.text, _is_not_command)
async def handle_homework_text(message: Message) -> None:
    """Принять свободный текст как задание (private, вне FSM, не команда)."""
    text = (message.text or "").strip()
    if not text:
        return

    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        result = await api_client.post_homework(message.from_user.id, text)
    except ApiError as error:
        await _handle_api_error(message, error)
        return
    except (httpx.ConnectError, httpx.TimeoutException) as error:
        logger.warning("Backend unavailable on post_homework: %s", error)
        await message.answer(SERVICE_UNAVAILABLE_TEXT)
        return
    except Exception:  # noqa: BLE001 — не роняем polling из-за одного апдейта
        logger.exception("Unexpected error on post_homework")
        await message.answer(GENERIC_ERROR_TEXT)
        return

    await message.answer(_format_posting_result(result))


@router.message(F.chat.type == ChatType.PRIVATE, StateFilter(None), ~F.text)
async def handle_unsupported_content(message: Message) -> None:
    """Фото/видео/документы пока не поддерживаем — просим текст."""
    await message.answer("Пока принимаю только текст.")


@router.callback_query(F.data.startswith("toggle:"))
async def handle_toggle(callback: CallbackQuery) -> None:
    """Отметить/снять отметку выполнения и обновить сообщение со списком."""
    homework_id = int(callback.data.split(":", 1)[1])
    try:
        result = await api_client.toggle_completion(
            homework_id, callback.from_user.id
        )
    except ApiError as error:
        if error.status_code == 404:
            await callback.answer("Задание не найдено", show_alert=True)
            return
        logger.warning("Backend returned %s: %s", error.status_code, error.detail)
        await callback.answer("Не удалось обновить отметку", show_alert=True)
        return

    completed = bool(result.get("completed"))
    await callback.answer("Отмечено ✅" if completed else "Отметка снята")

    items = await api_client.list_homework(callback.from_user.id)
    if items is None:
        return
    text, keyboard = format_homework_list(items, callback.from_user.id)
    try:
        await callback.message.edit_text(
            text, parse_mode="HTML", reply_markup=keyboard
        )
    except TelegramBadRequest as error:
        # Повторное нажатие на ту же кнопку даёт идентичный текст — это не ошибка.
        if "message is not modified" not in str(error):
            raise
