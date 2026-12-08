"""VK-бот Miracle (Шаг 27.3).

Отдельный процесс рядом с Telegram-ботом: работает через VK Groups Long Poll
API на голом `httpx`, без сторонних VK-фреймворков. Сообщения — plain text
(ВК не рендерит HTML/Markdown), клавиатуры — JSON.
"""

__all__ = ["__version__"]

__version__ = "27.3"
