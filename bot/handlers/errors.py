"""Глобальный обработчик ошибок: логируем стек и не роняем polling.

Ошибка в хендлере не должна останавливать бота: пользователь получает
понятный текст, а полный стек уходит в лог.
"""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import ErrorEvent

logger = logging.getLogger("miracle.bot.errors")

router = Router(name="errors")

GENERIC_ERROR_TEXT = "Что-то пошло не так, попробуйте позже"


async def _notify_user(error_event: ErrorEvent) -> None:
    """Ответить пользователю: на сообщение — текстом, на кнопку — алертом."""
    update = error_event.update
    if update.callback_query is not None:
        await update.callback_query.answer(text=GENERIC_ERROR_TEXT, show_alert=True)
    elif update.message is not None:
        await update.message.answer(GENERIC_ERROR_TEXT)


@router.errors()
async def handle_error(error_event: ErrorEvent) -> bool:
    """Залогировать ошибку со стеком и ответить пользователю.

    Возвращаем True: ошибка обработана, повторно её не поднимаем.
    """
    logger.error(
        "Unhandled error while processing update %s",
        error_event.update.update_id,
        exc_info=error_event.exception,
    )
    try:
        await _notify_user(error_event)
    except Exception:  # noqa: BLE001 — падение ответа не должно ронять polling
        logger.warning("Cannot notify user about the error", exc_info=True)
    return True
