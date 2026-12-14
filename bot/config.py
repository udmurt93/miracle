from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    telegram_bot_token: str = ""
    # --- VK-бот (Шаг 27.3) ---
    # Токен сообщества ВКонтакте с правами на сообщения и Long Poll.
    vk_bot_token: str = ""
    # ID сообщества: Groups Long Poll работает именно от имени сообщества.
    vk_group_id: int | None = None
    # Версия VK API: фиксируем явно, чтобы обновление на стороне VK не
    # меняло формат событий неожиданно.
    vk_bot_api_version: str = "5.199"
    # ID VK Mini App: из него собирается только кнопка open_app. Пусто —
    # кнопки нет. Ссылка приглашения собирается из VK_GROUP_ID.
    vk_app_id: int | None = None
    # Базовый URL FastAPI-бэкенда, к которому ходит бот.
    backend_url: str = "http://localhost:8000"
    # Публичный https-адрес Mini App для inline-кнопки «Открыть приложение».
    # Пусто — кнопка не показывается (нужен https, Telegram не примет http).
    webapp_url: str = ""
    # Внутренний секрет сервисных эндпоинтов рассылки уведомлений
    # (`GET /notifications/due`, `POST /notifications/mark-sent`). Пусто —
    # заголовок X-Internal-Secret не отправляется (проверка на бэкенде
    # выключена). Должен совпадать с INTERNAL_API_SECRET бэкенда.
    internal_api_secret: str = ""
    # Период опроса бэкенда фоновым планировщиком рассылки сводок (Шаг 24.2a).
    # Минимум 5 секунд: чаще опрашивать бессмысленно — окно догона у бэкенда
    # часовое, а лишние запросы только нагружают сервис.
    notification_poll_interval_seconds: int = Field(default=60, ge=5)
    # Потолок файла, который бот скачивает из VK и шлёт на бэкенд. Должен
    # совпадать с MAX_ATTACHMENT_BYTES бэкенда (по умолчанию 10 МБ).
    max_attachment_bytes: int = 10 * 1024 * 1024

    @field_validator("vk_group_id", "vk_app_id", mode="before")
    @classmethod
    def _empty_int_to_none(cls, value):
        """Пустые `VK_GROUP_ID=`/`VK_APP_ID=` в .env — «не задано»."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


settings = Settings()
