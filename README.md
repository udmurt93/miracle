# Miracle

Трекер домашних заданий: FastAPI-бэкенд + Telegram-бот (aiogram) + PostgreSQL.
Владелец группы присылает ДЗ свободным текстом, LLM структурирует его,
бот показывает список всей группе.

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

Ключи: `DATABASE_URL`, `TELEGRAM_BOT_TOKEN` (токен от @BotFather),
`BACKEND_URL` (по умолчанию `http://localhost:8000`), `GOOGLE_API_KEY`
(Google AI Studio — используется для парсинга ДЗ).

## 4. База данных

```bash
docker compose up -d
```

База данных: `miracle`, пользователь/пароль: `postgres`/`postgres`, порт `5432`.
Данные хранятся в томе `miracle_pgdata`.

## 5. Миграции

```bash
alembic upgrade head
```

## 6. Запуск бэкенда

```bash
uvicorn backend.app.main:app --reload
```

Проверка: `GET http://127.0.0.1:8000/health` → `{"status": "ok"}`.

## 7. Запуск бота

```bash
python -m bot.main
```

Бот ходит в бэкенд по `BACKEND_URL` и на старте проверяет `GET /health`:
если бэкенд недоступен, в лог уходит предупреждение, но бот всё равно
запускается — конкретный запрос ответит пользователю понятной ошибкой.

### Команды бота

| Команда | Что делает |
|---|---|
| `/start` | Начало: регистрация, создание группы, вступление по коду (в т.ч. по deep-link `https://t.me/<bot>?start=<код>`) |
| `/list` | Список заданий группы по предметам; кнопки отметки выполнения |
| `/schedule` | Расписание группы по дням недели; владелец удаляет слоты кнопками и добавляет предметы |
| `/leave` | Выйти из группы |
| `/members` | Участники и права (только владелец): выдать/снять право публикации, сменить политику для новых участников |

Любой другой текст в личке с ботом воспринимается как домашнее задание.

## Порядок запуска (кратко)

```bash
docker compose up -d           # 1. PostgreSQL
alembic upgrade head           # 2. миграции
uvicorn backend.app.main:app   # 3. бэкенд
python -m bot.main             # 4. бот — в отдельном терминале
```

## Тесты

```bash
pytest
```
