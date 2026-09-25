# Miracle

Скелет проекта Miracle: FastAPI backend + Telegram-бот (aiogram) + PostgreSQL.

## Требования

- Python 3.12+
- Docker и Docker Compose

## 1. Виртуальное окружение

```bash
python -m venv .venv
```

Windows:

```powershell
.venv\Scripts\activate
```

Linux/macOS:

```bash
source .venv/bin/activate
```

## 2. Зависимости

```bash
pip install -r requirements.txt
```

## 3. Настройка окружения

Скопируйте `.env.example` в `.env` и заполните значения:

```bash
cp .env.example .env
```

## 4. Postgres через docker-compose

```bash
docker compose up -d
```

База данных: `miracle`, пользователь/пароль: `postgres`/`postgres`, порт `5432`.
Данные хранятся в томе `miracle_pgdata`.

## 5. Запуск backend

```bash
uvicorn backend.app.main:app --reload
```

Проверка: `GET http://127.0.0.1:8000/health` → `{"status": "ok"}`.

## 6. Запуск бота

```bash
python -m bot.main
```

Команда `/start` отвечает текстом «Miracle bot запущен».

## Тесты

```bash
pytest
```
