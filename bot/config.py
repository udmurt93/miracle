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


settings = Settings()
