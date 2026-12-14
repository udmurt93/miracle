"""Фоновый планировщик рассылки сводок в VK (Шаг 27.4).

Раз в `NOTIFICATION_POLL_INTERVAL_SECONDS` спрашиваем у бэкенда
`GET /notifications/due?platform=vk` и отправляем каждому получателю
plain-text сводку через `messages.send`. Защита от дублей — тот же
`POST /notifications/mark-sent`, что и у Telegram-бота.

Ошибка одного получателя не рвёт рассылку остальным. Код VK `901`
(сообщество не может писать пользователю) считается постоянным: сводку
помечаем отправленной, иначе бот повторял бы попытку каждый тик.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from vk_bot import formatting
from vk_bot.keyboards import notification_digest_keyboard
from vk_bot.vk_api import VkApiError

logger = logging.getLogger("miracle.vk_bot.scheduler")

DEFAULT_POLL_INTERVAL_SECONDS = 60

# Постоянные ошибки доставки: повторять бессмысленно, помечаем отправленным.
PERMANENT_VK_ERRORS = frozenset({901})


async def _mark_sent(api_client, due: dict) -> None:
    """Отметить сводку доставленной; сбой отметки не рвёт цикл."""
    try:
        await api_client.mark_notification_sent(
            due["user_id"], str(due["local_date"])
        )
    except Exception:  # noqa: BLE001 — отметка не важнее остальной рассылки
        logger.exception(
            "Failed to mark VK notification sent for user %s", due.get("user_id")
        )


async def process_due_notifications_once(api, api_client) -> int:
    """Один тик рассылки; возвращает число успешно отправленных сводок.

    * `VkApiError` с постоянным кодом (901) — предупреждение, сводка
      помечается отправленной;
    * прочие ошибки VK, сеть и что угодно ещё — предупреждение, без отметки:
      следующий тик в пределах окна догона повторит отправку.
    """
    due_list = await api_client.get_due_notifications(platform="vk")
    sent = 0

    for due in due_list or []:
        peer_id = due.get("vk_user_id")
        if not peer_id:
            logger.warning(
                "Due VK notification for user %s has no vk_user_id", due.get("user_id")
            )
            continue

        text = formatting.to_plain_text(
            formatting.format_notification_digest(due)
        )
        parts = formatting.split_text(text)
        keyboard = notification_digest_keyboard()
        try:
            for index, part in enumerate(parts):
                await api.send_message(
                    int(peer_id),
                    part,
                    keyboard=keyboard if index == len(parts) - 1 else None,
                )
        except VkApiError as error:
            if error.code in PERMANENT_VK_ERRORS:
                logger.warning(
                    "VK notification for user %s is undeliverable (%s); marking as sent",
                    due.get("user_id"),
                    error,
                )
                await _mark_sent(api_client, due)
                continue
            logger.error(
                "Failed to send VK notification to user %s: %s",
                due.get("user_id"),
                error,
            )
            continue
        except (httpx.HTTPError, OSError) as error:
            logger.error(
                "Network error sending VK notification to user %s: %s",
                due.get("user_id"),
                error,
            )
            continue
        except Exception as error:  # noqa: BLE001 — сбой одного не рвёт цикл
            logger.error(
                "Failed to send VK notification to user %s: %s",
                due.get("user_id"),
                error,
            )
            continue

        await _mark_sent(api_client, due)
        sent += 1

    if due_list:
        logger.info("Sent %s of %s due VK notifications", sent, len(due_list))
    return sent


async def run_notification_scheduler(
    api,
    api_client,
    interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS,
    *,
    sleep=asyncio.sleep,
) -> None:
    """Бесконечный цикл: тик, пауза, повтор.

    `CancelledError` пробрасывается: по SIGTERM задача отменяется в `main`,
    и это штатная остановка, а не сбой тика.
    """
    while True:
        try:
            await process_due_notifications_once(api, api_client)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — планировщик не должен умирать
            logger.exception("VK notification scheduler tick failed")
        await sleep(interval_seconds)


__all__ = [
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "PERMANENT_VK_ERRORS",
    "process_due_notifications_once",
    "run_notification_scheduler",
]
