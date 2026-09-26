# Miracle — прогресс проекта

Трекер домашних заданий: Telegram-бот + FastAPI-бэкенд + PostgreSQL.
Староста пишет ДЗ свободным текстом, LLM структурирует, бот показывает список группе.

## Выполненные шаги

### Шаг 1 — скелет проекта ✅
Каркас для проверки, что всё запускается (без бизнес-логики).

| Файл | Что делает |
|---|---|
| `.gitignore` | Игноры Python, venv, `.env`, `__pycache__`, `*.db`, docker-тома |
| `.env.example` | Шаблон секретов: `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `GOOGLE_API_KEY`, `STAROSTA_SECRET_CODE` |
| `docker-compose.yml` | Один сервис `postgres:15`, порт 5432, том `miracle_pgdata`, БД `miracle` |
| `requirements.txt` | fastapi, uvicorn, sqlalchemy>=2.0, alembic, psycopg[binary], pydantic-settings, aiogram>=3.0, google-genai, python-dotenv, pytest |
| `backend/app/main.py` | FastAPI `Miracle API`, эндпоинт `GET /health` → `{"status":"ok"}` |
| `backend/app/config.py` | `Settings` (pydantic-settings): `DATABASE_URL`, `GOOGLE_API_KEY` из `.env` |
| `backend/app/db.py` | Sync SQLAlchemy: `engine` + `SessionLocal` |
| `backend/app/llm/client.py` | `get_llm_client()` — фабрика google-genai клиента; без ключа явно падает |
| `bot/config.py` | `Settings` для `TELEGRAM_BOT_TOKEN` |
| `bot/main.py` | aiogram-бот, `/start` → «Miracle bot запущен» |
| `README.md` | Команды: venv, зависимости, docker-compose, uvicorn, запуск бота |

### Шаг 2 — модели БД и первая миграция ✅
| Файл | Что делает |
|---|---|
| `backend/app/models.py` | 6 моделей SQLAlchemy 2.0: `Group`, `User`, `Subject`, `HomeworkItem`, `Attachment`, `Completion` + `Base`, все `relationship(back_populates=...)` |
| `alembic.ini` | `script_location` на `backend/alembic`; `sqlalchemy.url` пустой — URL не хардкодится |
| `backend/alembic/env.py` | URL берётся из `Settings.DATABASE_URL`, `target_metadata = Base.metadata` |
| `backend/alembic/versions/4832d721fdac_initial_schema.py` | Создание всех 6 таблиц (и downgrade) |
| `tests/unit/test_models.py` | Проверка таблиц, unique/FK-констрейнтов, nullable, связей (без БД) |

### Шаг 3 — LLM-парсер ДЗ ✅
| Файл | Что делает |
|---|---|
| `backend/app/llm/schemas.py` | `ParsedHomework`: subject, description, deadline, needs_clarification, clarification_question |
| `backend/app/llm/parser.py` | `parse_homework_text(...)` через structured output Gemini; `LLMParsingError` с сырым ответом; защитная проверка контракта: `subject=None` + `needs_clarification=False` принудительно даёт `True` и дефолтный вопрос |
| `tests/unit/test_parser.py` | тесты с моком клиента: успех, контекст/structured output, уточнение, невалидный JSON/форма, пустой ответ, инжекция `get_llm_client`, нарушенный контракт (subject=null, flag=false) даёт форс уточнения |

### Шаг 4 — FastAPI-эндпоинты ДЗ ✅
| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | Pydantic-схемы API: `GroupOut`, `UserOut`, `SubjectOut`, `HomeworkCreate`, `HomeworkOut` (отдельно от `llm/schemas.py`) |
| `backend/app/crud.py` | `get_or_create_group/user/subject`, `create_homework`, `list_homework` (сортировка), `toggle_completion` — везде явная `Session` |
| `backend/app/db.py` | + `get_db()` — FastAPI-зависимость «сессия на запрос» |
| `backend/app/routers/homework.py` | `POST /homework`, `GET /homework?telegram_chat_id=`, `POST /homework/{id}/toggle-completion?telegram_user_id=` |
| `backend/app/main.py` | роутер подключён через `include_router` |
| `tests/conftest.py` | фикстуры SQLite in-memory (`StaticPool`) |
| `tests/unit/test_crud.py` | unit-тесты CRUD на реальной SQLite (идемпотентность, сортировка, toggle) |
| `tests/integration/test_homework_api.py` | API через `TestClient`, `parse_homework_text` замокан |
| `backend/app/llm/parser.py` | (в рамках шага) `_enforce_clarification_contract`: `subject=None` + `needs_clarification=False` принудительно дают `True` и дефолтный вопрос (гарантия кодом, не промптом). Retry на tenacity (`_generate_with_retry`): 3 попытки, экспоненциальная задержка 1s/2s/4s, только временные ошибки 503/429. Постоянные ошибки (400/401/403) — сразу `LLMUnavailableError` без повторов; исчерпанные попытки тоже дают `LLMUnavailableError` |
| `tests/unit/test_parser.py` | (в рамках шага) + нарушенный контракт (subject=null, flag=false) форсит уточнение; вопрос модели сохраняется; валидный ответ не трогается; 2×503 → успех на 3-й попытке; 429 тоже ретраится; все 503 → `LLMUnavailableError`; 400 — один вызов без повторов |
| `requirements.txt` | (в рамках шага) + `tenacity>=8.2.3,<9.2.0` — прямой импорт в parser.py (раньше была только транзитивной через google-genai) |

### Шаг 5 — дедупликация домашних заданий ✅
| Файл | Что делает |
|---|---|
| `backend/app/llm/schemas.py` | + `DuplicateCheckResult`: одно поле `duplicate_of_id: int | None` |
| `backend/app/llm/parser.py` | + `check_duplicate(raw_text, candidates, client=None)`: пустые candidates → `None` без вызова LLM; `response_schema=DuplicateCheckResult`; retry вынесен в общий декоратор `_retry_transient` (используют и парсер, и дедуп — код не дублируется); защита от галлюцинации: id не из candidates → `None` |
| `backend/app/crud.py` | + `get_recent_homework_for_subject(session, group_id, subject_id, days=14, limit=10)`: `subject_id=None` → пустой список (дедуп только для заданий с определённым предметом) |
| `backend/app/schemas.py` | + `HomeworkOut.is_duplicate: bool = False` |
| `backend/app/routers/homework.py` | В `POST /homework` после парсинга и до `create_homework`: получаем candidates, вызываем `check_duplicate`; при попадании возвращаем существующий item с `is_duplicate=True`, новую запись не создаём |
| `tests/unit/test_parser.py` | + пустые candidates → `None` и LLM не вызван (клиент-«взрыватель»); корректный id; id вне списка → `None`; `duplicate_of_id=None`; ретрай 503 |
| `tests/unit/test_crud.py` | + `get_recent_homework_for_subject`: `None` → `[]`; фильтр по subject и group; лимит и порядок по свежести |
| `tests/integration/test_homework_api.py` | + autouse-фикстура `_no_real_llm` (по умолчанию мокает `check_duplicate`, чтобы POST не уходил в сеть); + тест дедупа (два POST → одна запись, второй ответ `is_duplicate=True` с id первой); + `is_duplicate=False` для обычного POST |


## Важные решения

- **Sync SQLAlchemy** — по обоснованию из `AGENTS.md` (малая нагрузка, простота).
- **`Base` живёт в `models.py`**, а не в `db.py` — на него ссылается Alembic.
- **Alembic URL инжектится в `env.py`** из настроек; `%` экранируется, чтобы не сломал configparser.
- **`onupdate=func.now()`** у `updated_at` — клиентская логика SQLAlchemy, в DDL не попадает (в миграции только `server_default=now()`).
- **Structured output**, а не ручной парсинг JSON: `response_mime_type="application/json"` + `response_schema=ParsedHomework`; ответ дополнительно валидируется pydantic.
- **Ошибки LLM не глотаются**: невалидный/пустой ответ → `LLMParsingError` с `raw_response`; недоступность API (503/429 после ретраев) → отдельный `LLMUnavailableError`. Разные причины отказа — разные исключения.
- **429 ретраится как `ClientError`**: в google-genai класс исключения выбирается по HTTP-коду (4xx → ClientError, 5xx → ServerError), поэтому retry-предикат проверяет `isinstance(APIError) and code in (503, 429)`, а не только `ServerError`.
- **Retry-тесты без реальных пауз**: autouse-фикстура подменяет `wait` на `wait_none()` у `_generate_with_retry.retry` — логика повторов не трогается.
- **Имя модели** вынесено в константу `DEFAULT_MODEL = "gemini-3.1-flash-lite"`.
- **Тесты на каждую фичу** (требование `AGENTS.md`), тесты парсера не ходят в сеть — клиент инжектится моком.
- **docker-compose** читает `POSTGRES_USER/PASSWORD/DB` из `.env` с дефолтами `postgres/postgres/miracle`, не засоряя `.env.example` лишними ключами.
- **Локальный venv на Python 3.13.12**, хотя в `AGENTS.md` целевой 3.12 — код совместим, но стоит держать в голове.
- **`needs_clarification` / `clarification_question` не хранятся в БД**: в модели `HomeworkItem` (Шаг 2) таких колонок нет, а новая миграция в этом шаге не планировалась. На `POST /homework` они берутся из `ParsedHomework`, на `GET /homework` возвращаются `false` / `null`. Персистенция — кандидат на следующий шаг (уточняющий диалог).
- **CRUD без глобального состояния**: каждая функция принимает `Session` аргументом, коммит делает роутер — так проще тестировать на SQLite.
- **Сортировка списка** — `subject.name NULLS LAST`, `deadline NULLS LAST`, затем `created_at`; задания без предмета уезжают в конец.
- **`get_or_create_user` обновляет `full_name`/`group_id`** у существующего пользователя, если пришли новые данные.
- **Retry вынесен в общий декоратор `_retry_transient`**: парсер ДЗ и проверка дубликатов используют одну retry-политику (3 попытки, экспоненциальная задержка, только 503/429), код не дублируется.
- **Дедуп только для заданий с определённым предметом**: `get_recent_homework_for_subject` с `subject_id=None` сразу возвращает `[]`, чтобы не сравнивать задания без предмета.
- **Пустые candidates → LLM не вызывается**: экономия токенов и латентности на первом задании по предмету.
- **Защита от галлюцинации в `check_duplicate`**: `duplicate_of_id`, которого нет среди candidates, трактуется как `None`.
- **`is_duplicate` — поле ответа, не БД**: флаг выставляется только в ответе POST при дедупе; `GET /homework` всегда отдаёт `false` (схема `HomeworkOut`).
- **Интеграционные тесты изолируют LLM по умолчанию**: autouse-фикстура `_no_real_llm` мокает `check_duplicate`, чтобы POST не уходил в сеть.

## Текущий статус

- Контейнер `miracle-postgres` (PostgreSQL 15.19) поднят, миграция применена, `alembic check` — без расхождений.
- `pytest tests -q` → **45 passed** (тесты Шагов 2–5, включая фиксы парсера и дедупликацию).
- Версии: SQLAlchemy 2.1.0, Alembic 1.20.0, google-genai 2.25.0, tenacity 9.1.4.

## Что дальше (предложение)

1. **Персистенция `needs_clarification`/`clarification_question`** — новая Alembic-миграция, чтобы `GET /homework` отдавал реальные значения.
2. **Сопоставление предметов** с существующими в группе (нормализация, не плодить дубли).
3. **Проверка ролей** (starosta/admin) на уровне сервиса, `STAROSTA_SECRET_CODE`.
4. **Хендлеры бота**: староста присылает ДЗ → парсинг → подтверждение; студенты получают список по предметам.
5. **Уточняющий диалог** при `needs_clarification=True`.
6. **Вложения** (фото/документы) — сохранение Telegram file_id.
7. **Интеграционные тесты** полного pipeline создания ДЗ (сейчас LLM замокан).

> Пункты 1–7 — предложение по декомпозиции; порядок и состав уточняются перед реализацией (правило «один шаг за раз»).
