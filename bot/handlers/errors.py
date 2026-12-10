"""Глобальный обработчик ошибок: логируем стек и не роняем polling.

Ошибка в хендлере не должна останавливать бота: пользователь получает
понятный текст, а полный стек уходит в лог. 5xx и сетевые сбои показываются
как «сервис недоступен», остальные — как общая ошибка (`docs/BOT_UX.md` 13.4).
"""

from __future__ import annotations

import logging

import httpx
from aiogram import Router
from aiogram.types import ErrorEvent

from bot.api_client import ApiError
from bot_shared.texts import GENERIC_ERROR_TEXT, SERVICE_UNAVAILABLE_TEXT, api_error_text

logger = logging.getLogger("miracle.bot.errors")

router = Router(name="errors")


def _error_text(error: BaseException | None) -> str:
    """Текст для пользователя по типу ошибки: сервис / общая ошибка."""
    if isinstance(error, ApiError):
        return api_error_text(error.status_code)
    if isinstance(error, httpx.HTTPError):
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


async def _notify_user(error_event: ErrorEvent) -> None:
    """Ответить пользователю: на сообщение — текстом, на кнопку — алертом."""
    text = _error_text(error_event.exception)
    update = error_event.update
    if update.callback_query is not None:
        await update.callback_query.answer(text=text, show_alert=True)
    elif update.message is not None:
        await update.message.answer(text)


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
