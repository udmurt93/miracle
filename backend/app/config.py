from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Драйвер SQLAlchemy, который проект использует для PostgreSQL (psycopg 3).
POSTGRES_DRIVER = "postgresql+psycopg"

# Префиксы, которые отдают хостинги (Railway — `postgres://` или
# `postgresql://`). Порядок важен: `postgresql://` не должен перехватывать
# уже нормализованный `postgresql+psycopg://`.
_POSTGRES_URL_PREFIXES = ("postgres://", "postgresql://")


def normalize_database_url(url: str) -> str:
    """Привести DATABASE_URL хостинга к диалекту SQLAlchemy проекта.

    Railway (и Heroku-совместимые панели) отдают `postgres://...` или
    `postgresql://...`, а SQLAlchemy 2.0 с psycopg 3 ждёт
    `postgresql+psycopg://`. Уже нормализованные строки и `sqlite://`
    возвращаются без изменений, поэтому функция идемпотентна.
    """
    if not url:
        return url
    stripped = url.strip()
    lowered = stripped.lower()
    for prefix in _POSTGRES_URL_PREFIXES:
        if lowered.startswith(prefix):
            return POSTGRES_DRIVER + "://" + stripped[len(prefix):]
    return stripped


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
    # Резервная модель: используется, если основная исчерпала повторы
    # (503 UNAVAILABLE «high demand») или ответила фатально (404 NOT_FOUND
    # после вывода модели из эксплуатации). Пустая строка или та же модель —
    # резерва нет.
    gemini_fallback_model: str = "gemini-3.5-flash"
    # Резервный OpenAI-совместимый провайдер (например, NVIDIA NIM): нужен,
    # когда обе модели Gemini отвечают 503 «high demand» и демонстрация не
    # должна останавливаться. Все три поля обязательны: пока хотя бы одно
    # пустое, резервного провайдера нет.
    fallback_llm_base_url: str = ""
    fallback_llm_api_key: str = ""
    fallback_llm_model: str = ""
    # Токен бота нужен бэкенду для проверки подписи initData Mini App.
    telegram_bot_token: str = ""
    # Username бота — из него собирается deep-link приглашения. Без "@".
    telegram_bot_username: str = "MiracleTracker_bot"
    # Секрет VK Mini App: им подписываются launch params (query string).
    # Пустая строка — VK-вход не настроен (503, как пустой TELEGRAM_BOT_TOKEN).
    vk_app_secret: str = ""
    # ID приложения VK: если задан, `vk_app_id` из launch params обязан
    # совпадать. None — проверка выключена (локальная разработка и тесты).
    vk_app_id: int | None = None
    # Числовой ID сообщества VK (без минуса): из него собирается ссылка
    # приглашения в бота — https://vk.com/write-<id>?ref=join_<code>.
    vk_group_id: int | None = None
    # Секрет JWT. Если не задан, используется SHA-256 от токена бота: отдельная
    # настройка нужна, чтобы можно было менять её независимо от токена.
    auth_secret: str | None = None
    auth_token_ttl_seconds: int = 86400
    auth_init_data_max_age_seconds: int = 86400
    # Локальное хранилище вложений. Путь относительный к рабочей директории
    # процесса бэкенда; сама папка в git не попадает (см. .gitignore).
    attachments_dir: str = "storage/attachments"
    # Потолок размера одного файла. Совпадает с лимитом импорта расписания:
    # 10 МБ — разумный компромисс для JSON+base64 и Telegram Bot API.
    max_attachment_bytes: int = 10 * 1024 * 1024
    # URL Telegram Mini App (кнопка в боте). Пусто — кнопка не показывается,
    # пока приложение не развёрнуто на https-домене.
    webapp_url: str = ""
    # Локальный dev-вход по telegram_user_id без подписи Telegram. Строго
    # выключен по умолчанию: включает только явный WEBAPP_DEV_MODE=true.
    webapp_dev_mode: bool = False
    # Внутренний секрет сервисных эндпоинтов рассылки уведомлений
    # (`GET /notifications/due`, `POST /notifications/mark-sent`). Планировщик
    # передаёт его в заголовке X-Internal-Secret. Пустая строка — проверка
    # выключена (локальная разработка и тесты).
    internal_api_secret: str = ""
    # Хранилище вложений: `local` — файлы на диске (ATTACHMENTS_DIR),
    # `s3` — S3-совместимое (Railway Bucket, MinIO, R2). В режиме `s3`
    # обязательны endpoint, bucket и ключи: иначе S3Client не создастся.
    storage_backend: Literal["local", "s3"] = "local"
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    # Railway Bucket использует регион `auto`.
    s3_region: str = "auto"
    # Стиль адресации бакета: `virtual` — `<bucket>.<endpoint_host>/<key>`
    # (новые Railway Storage Buckets), `path` — `<endpoint_host>/<bucket>/<key>`
    # (старые бакеты, MinIO, R2).
    s3_addressing_style: Literal["virtual", "path"] = "virtual"
    s3_prefix: str = "attachments"

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        """`DATABASE_URL` из окружения всегда приходит в диалекте проекта."""
        return normalize_database_url(value)

    @field_validator("vk_app_id", "vk_group_id", mode="before")
    @classmethod
    def _empty_vk_id_to_none(cls, value):
        """Пустые `VK_APP_ID=`/`VK_GROUP_ID=` — «не задан», а не ошибка int."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    """Единственный экземпляр настроек (и точка, где читается `.env`).

    `lru_cache` нужен не ради скорости, а чтобы у процесса была ОДНА настройка:
    тесты сбрасывают кэш (`get_settings.cache_clear()`) и тем самым проверяют,
    что `GEMINI_MODEL` из окружения реально доходит до вызова модели.
    """
    return Settings()


settings = get_settings()
