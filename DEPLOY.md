# Деплой Miracle на Railway

## Архитектура

Один проект Railway, два сервиса:

- **App** — Docker-образ с FastAPI, Telegram-ботом и VK-ботом в одном
  контейнере (`entrypoint.py`: миграции → uvicorn → ожидание `/health` →
  Telegram-бот → VK-бот на Long Poll). VK-бот необязателен: без
  `VK_BOT_TOKEN`/`VK_GROUP_ID` контейнер работает как раньше.
- **PostgreSQL** — база, миграции применяются автоматически при старте App.
- **Railway Bucket** — S3-совместимое хранилище вложений
  (`STORAGE_BACKEND=s3`). Локальный диск контейнера на Free/Trial не
  гарантирован, поэтому вложения держим в бакете.

Такая схема укладывается в Railway Trial и Free (в пределах $5/мес).

## Пошаговый деплой

### 1. Проект из GitHub

1. В Railway: **New Project → Deploy from GitHub repo**.
2. Выберите репозиторий Miracle. Railway сам найдёт `Dockerfile`
   и `railway.toml`.
3. Сервис App пока не запустится без БД — это нормально, идём дальше.

### 2. PostgreSQL и Bucket

1. В том же проекте: **New → Database → PostgreSQL**.
2. **New → Bucket** (Railway Bucket). После создания откройте вкладку
   переменных бакета — оттуда берутся endpoint, имя, ключи и регион.

### 3. Переменные окружения сервиса App

Откройте App → **Variables** и задайте:

| Переменная | Значение |
|---|---|
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `STORAGE_BACKEND` | `s3` |
| `S3_ENDPOINT_URL` | endpoint бакета (Railway Bucket) |
| `S3_BUCKET` | имя бакета |
| `S3_ACCESS_KEY_ID` | access key бакета |
| `S3_SECRET_ACCESS_KEY` | secret key бакета |
| `S3_REGION` | регион бакета (обычно `auto`) |
| `S3_ADDRESSING_STYLE` | `virtual` для новых Railway Storage Buckets; `path` для старых бакетов/MinIO/R2 |
| `S3_PREFIX` | `attachments` (опционально) |
| `TELEGRAM_BOT_TOKEN` | токен из `@BotFather` |
| `TELEGRAM_BOT_USERNAME` | username бота без `@` |
| `VK_BOT_TOKEN` | токен сообщества ВКонтакте (сообщения + Long Poll) |
| `VK_GROUP_ID` | ID сообщества ВКонтакте: бот, ссылка-приглашение и QR |
| `VK_BOT_API_VERSION` | версия VK API (по умолчанию `5.199`) |
| `VK_APP_ID` | ID VK Mini App для кнопки `open_app` |
| `GOOGLE_API_KEY` | ключ Google AI Studio (Gemini) |
| `GEMINI_MODEL` | основная модель (по умолчанию `gemini-3.5-flash-lite`) |
| `GEMINI_FALLBACK_MODEL` | резервная модель Gemini (опционально) |
| `FALLBACK_LLM_BASE_URL` | резервный OpenAI-совместимый провайдер (опционально) |
| `FALLBACK_LLM_API_KEY` | ключ резервного провайдера (опционально) |
| `FALLBACK_LLM_MODEL` | модель резервного провайдера (опционально) |
| `INTERNAL_API_SECRET` | общий секрет бэкенда и бота для рассылки уведомлений |
| `AUTH_SECRET` | секрет JWT (если пуст — берётся SHA-256 от токена бота) |
| `WEBAPP_DEV_MODE` | **`false`** в проде |
| `WEBAPP_URL` | `https://<domain>.up.railway.app/app` |

Секреты (`INTERNAL_API_SECRET`, `AUTH_SECRET`) сгенерируйте локально:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

`INTERNAL_API_SECRET` должен совпадать у бэкенда и бота — они живут в одном
контейнере, поэтому достаточно одной переменной.

> **Важно:** dev-авторизация (`WEBAPP_DEV_MODE`) в проде должна быть
> выключена — только `false`. Она открывает вход по `dev_user_id` без подписи
> Telegram.

Для Railway Bucket значения `S3_*` удобно задавать ссылками на переменные
бакета (`${{Bucket.<VAR>}}`): имена полей зависят от версии панели, поэтому
сверьтесь с вкладкой переменных бакета.

> **Адресация бакета.** Новые Railway Storage Buckets требуют
> virtual-hosted-style (`https://<bucket>.<endpoint_host>/<key>`), поэтому
> `S3_ADDRESSING_STYLE` по умолчанию — `virtual`. Старые бакеты, MinIO и R2
> работают через path-style: для них задайте `S3_ADDRESSING_STYLE=path`.

### 4. Публичный домен и Mini App

1. App → **Settings → Networking → Generate Domain**.
2. Скопируйте `https://<domain>.up.railway.app/app` в переменную `WEBAPP_URL`
   и передеплойте сервис.
3. В Telegram у `@BotFather`:
   - `/setmenubutton` — кнопка меню открывает `WEBAPP_URL`;
   - либо `/newapp` — регистрация Mini App с тем же URL.

Telegram принимает только `https`, поэтому домен Railway обязателен.

### 5. Подключение VK-бота

1. В сообществе: **Управление → Работа с API → Ключи доступа** — создайте
   ключ с правами «Сообщения сообщества» и положите его в `VK_BOT_TOKEN`.
2. **Управление → Сообщения → Настройки для бота** — включите сообщения.
3. **Управление → Работа с API → Long Poll API** — включите Long Poll
   (версия 5.199) и отметьте события `message_new` (входящее сообщение) и
   `message_event` (нажатие callback-кнопки). Без этого бот запустится, но
   не получит ни одного события.
4. `VK_GROUP_ID` — числовой ID сообщества (без минуса): из него собираются
   ссылка-приглашение в бота (`vk.com/write-<id>?ref=join_<код>`) и QR.
   `VK_APP_ID` — ID Mini App, если нужна кнопка «Приложение».
5. Проверьте, что сообщество может писать пользователям, которые первыми
   написали боту (политика VK).

### 6. Чек-лист после деплоя

- `GET https://<domain>.up.railway.app/health` → `200 {"status": "ok"}`
  (проверяет и БД).
- В логах App видны успешные миграции, старт uvicorn и бота.
- `/start` в Telegram отвечает, бот показывает меню.
- Если заданы `VK_BOT_TOKEN` и `VK_GROUP_ID`, в логах есть `Starting VK bot`,
  а сообщество отвечает на `/start` во ВКонтакте; иначе — INFO
  `VK bot is not started: ...` и контейнер продолжает работать.
- Mini App открывается с телефона по кнопке из бота.
- Загрузка вложения работает; после редеплоя файл открывается (значит, S3).
- Парсинг расписания через Gemini отвечает без ошибок (проверьте лимиты ключа).

### 6. Локальный запуск контейнера

```bash
docker build -t miracle .
docker run --rm -p 8000:8000 --env-file .env \
  -e RUN_BOT=false miracle
```

`RUN_BOT=false` удобен для локальной проверки только API. Для миграций
используется тот же `entrypoint.py`; при необходимости их можно отключить
`RUN_MIGRATIONS=false`.

**Лимиты Railway Free:** $5 бесплатных кредитов в месяц. Один App + PostgreSQL
+ Bucket обычно укладываются, но следите за расходом в панели Usage.
