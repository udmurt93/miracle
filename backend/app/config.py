from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/miracle"
    google_api_key: str = ""
    # Имя модели Gemini для всех вызовов llm-слоя: смена модели — правка .env,
    # а не кода. Дефолт должен совпадать с `.env.example` и parser.DEFAULT_MODEL.
    gemini_model: str = "gemini-3.5-flash-lite"


@lru_cache
def get_settings() -> Settings:
    """Единственный экземпляр настроек (и точка, где читается `.env`).

    `lru_cache` нужен не ради скорости, а чтобы у процесса была ОДНА настройка:
    тесты сбрасывают кэш (`get_settings.cache_clear()`) и тем самым проверяют,
    что `GEMINI_MODEL` из окружения реально доходит до вызова модели.
    """
    return Settings()


settings = get_settings()
