"""Контекст VK-бота: отправка сообщений и диспатч событий.

`VkBot` связывает API, FSM и синхронизацию профиля. Хэндлеры получают этот
объект и не знают, откуда пришло событие — из Long Poll или из теста.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from vk_bot import formatting
from vk_bot.fsm import Fsm
from vk_bot.handlers import dispatch_callback, dispatch_message
from vk_bot.keyboards import main_keyboard
from vk_bot.longpoll import VkCallback, VkMessage
from vk_bot.profiles import ProfileSync
from vk_bot.vk_api import VkApi

logger = logging.getLogger("miracle.vk_bot")


@dataclass
class VkBot:
    """Всё состояние процесса VK-бота."""

    api: VkApi
    fsm: Fsm
    profiles: ProfileSync
    vk_app_id: int | None = None
    group_id: int | None = None

    async def send(
        self,
        peer_id: int,
        text: str,
        keyboard: dict | None = None,
        attachment: str | list[str] | None = None,
    ):
        # VK не умеет HTML/Markdown: любой текст из TG-форматтеров или данных
        # приходит сюда, поэтому разметку снимаем в одной точке отправки.
        text = formatting.to_plain_text(text)
        return await self.api.send_message(
            peer_id,
            text,
            keyboard=keyboard,
            attachment=attachment,
        )

    async def send_main_menu(self, peer_id: int, text: str) -> None:
        """Сообщение с постоянным нижним меню."""
        await self.send(peer_id, text, keyboard=main_keyboard(self.vk_app_id))

    async def send_long(
        self,
        peer_id: int,
        text: str,
        keyboard: dict | None = None,
        attachment: str | list[str] | None = None,
    ) -> None:
        """Отправить длинный текст частями (лимит VK ~4096 символов).

        Клавиатура и вложение крепятся к последней/первой части: иначе они
        повторились бы под каждой частью.
        """
        text = formatting.to_plain_text(text)
        parts = formatting.split_text(text)
        for index, part in enumerate(parts):
            is_last = index == len(parts) - 1
            await self.send(
                peer_id,
                part,
                keyboard=keyboard if is_last else None,
                attachment=attachment if index == 0 else None,
            )

    async def edit(
        self,
        callback: VkCallback,
        text: str,
        keyboard: dict | None = None,
    ) -> None:
        """Перерисовать сообщение callback-кнопки; при сбое — новое сообщение."""
        text = formatting.to_plain_text(text)
        if len(text) > 4000:
            # VK не примет такой текст в edit: отправляем новыми сообщениями,
            # старое останется выше с неактуальными кнопками.
            await self.send_long(callback.peer_id, text, keyboard=keyboard)
            return
        try:
            await self.api.edit_message(
                callback.peer_id,
                conversation_message_id=callback.conversation_message_id,
                text=text,
                keyboard=keyboard,
            )
        except Exception as error:  # noqa: BLE001 — сообщение могло быть удалено
            logger.info("Cannot edit VK message for %s: %s", callback.user_id, error)
            await self.send(callback.peer_id, text, keyboard=keyboard)

    async def handle_message(self, message: VkMessage) -> None:
        """Обработать `message_new`, не роняя цикл Long Poll."""
        try:
            await self.profiles.sync(message.user_id)
            await dispatch_message(self, message)
        except Exception:  # noqa: BLE001 — одно событие не должно убивать бота
            logger.exception("VK message handler failed for %s", message.user_id)
            try:
                await self.send_main_menu(
                    message.peer_id, formatting.GENERIC_ERROR_TEXT
                )
            except Exception:  # noqa: BLE001
                logger.exception("Cannot report VK handler error")

    async def handle_callback(self, callback: VkCallback) -> None:
        """Обработать `message_event` и обязательно ответить на нажатие."""
        event_data: dict | None = None
        try:
            await self.profiles.sync(callback.user_id)
            event_data = await dispatch_callback(self, callback)
        except Exception:  # noqa: BLE001
            logger.exception("VK callback handler failed for %s", callback.user_id)
            event_data = {"type": "show_snackbar", "text": formatting.GENERIC_ERROR_TEXT}
        try:
            await self.api.send_event_answer(
                callback.event_id,
                callback.user_id,
                callback.peer_id,
                event_data,
            )
        except Exception as error:  # noqa: BLE001 — ответ на событие не критичен
            logger.warning("Cannot answer VK event %s: %s", callback.event_id, error)


__all__ = ["VkBot"]
