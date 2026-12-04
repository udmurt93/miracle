from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    telegram_bot_token: str = ""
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


settings = Settings()
