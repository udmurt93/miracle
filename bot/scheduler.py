"""Фоновый планировщик рассылки сводок о дедлайнах (Шаг 24.2a).

Бот раз в `NOTIFICATION_POLL_INTERVAL_SECONDS` спрашивает у бэкенда
`GET /notifications/due` и отправляет каждому получателю готовую сводку.
Вся логика выбора «кому и что» живёт на бэкенде (Шаг 24.1): здесь только
отправка и защита от дублей через `POST /notifications/mark-sent`.

Ошибка на одном получателе НЕ прерывает рассылку остальным — иначе один
заблокировавший бота пользователь задерживал бы всех.
"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

from bot.formatting import format_notification_digest
from bot.keyboards import notification_digest_keyboard

logger = logging.getLogger("miracle.bot.scheduler")

# Значение по умолчанию совпадает с `NOTIFICATION_POLL_INTERVAL_SECONDS` в
# конфиге: минута — компромисс между точностью и нагрузкой на бэкенд.
DEFAULT_POLL_INTERVAL_SECONDS = 60


async def _mark_sent(api_client, due: dict) -> None:
    """Отметить сводку доставленной; сбой отметки не должен ронять цикл.

    `local_date` может прийти и строкой, и `date` — приводим к ISO-строке,
    которую ждёт бэкенд.
    """
    try:
        await api_client.mark_notification_sent(
            due["user_id"], str(due["local_date"])
        )
    except Exception:  # noqa: BLE001 — отметка не важнее остальной рассылки
        logger.exception(
            "Failed to mark notification sent for user %s", due.get("user_id")
        )


async def process_due_notifications_once(bot: Bot, api_client) -> int:
    """Один тик рассылки: отправить все готовые сводки.

    Возвращает число успешно доставленных сообщений. Ошибки отправки
    обрабатываются по каждому получателю отдельно:

    * `TelegramForbiddenError` (бот заблокирован / чат недоступен) — сводку
      всё равно помечаем отправленной, иначе заблокировавший пользователь
      получал бы попытку каждую минуту весь час;
    * прочие ошибки (`TelegramAPIError`, сеть, что угодно) — НЕ помечаем:
      следующий тик в пределах 60-минутного окна повторит отправку.
    """
    due_list = await api_client.get_due_notifications()
    sent = 0

    for due in due_list or []:
        text = format_notification_digest(due)
        keyboard = notification_digest_keyboard()
        try:
            await bot.send_message(
                chat_id=due["telegram_user_id"],
                text=text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
        except TelegramForbiddenError as error:
            logger.warning(
                "Notification for user %s is forbidden (%s); marking as sent",
                due.get("user_id"),
                error,
            )
            await _mark_sent(api_client, due)
            continue
        except Exception as error:  # noqa: BLE001 — сбой одного не рвёт цикл
            logger.error(
                "Failed to send notification to user %s: %s",
                due.get("user_id"),
                error,
            )
            continue

        await _mark_sent(api_client, due)
        sent += 1

    if due_list:
        logger.info("Sent %s of %s due notifications", sent, len(due_list))
    return sent


async def run_notification_scheduler(
    bot: Bot,
    api_client,
    interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS,
) -> None:
    """Бесконечный цикл рассылки: тик, пауза, повтор.

    Исключения тика перехватываются: временная недоступность бэкенда не должна
    навсегда останавливать фоновую задачу. `CancelledError` пробрасывается —
    это штатная остановка бота, и её нельзя глотать.
    """
    while True:
        try:
            await process_due_notifications_once(bot, api_client)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — планировщик не должен умирать
            logger.exception("Notification scheduler tick failed")
        await asyncio.sleep(interval_seconds)
