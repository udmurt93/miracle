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

### Шаг 6 — модели под инвайт-коды и права + расписание ✅
Архитектурный рефакторинг: группа перестаёт быть Telegram-чатом и становится
виртуальным пространством с инвайт-кодом, чтобы один способ присоединения
работал и для Telegram, и для VK. Схемы API и роутеры — Шаг 7 (не трогались).

| Файл | Что делает |
|---|---|
| `backend/app/models.py` | `Group`: убран `telegram_chat_id`; + `invite_code` (String, unique, not null), `owner_user_id` (FK `users.id`, not null), `posting_policy` (String, not null, `server_default='owner_only'`; значения `owner_only`/`everyone`). `User`: `group_id` → nullable, убран `is_starosta`, + `can_post` (Boolean, not null, `default=False`, `server_default='false'`). Новая `ScheduleEntry`: `group_id` (FK, not null), `weekday` (Integer 0–6), `subject_id` (FK, not null), `created_at`, `UniqueConstraint(group_id, weekday, subject_id)`. `relationship()` с явным `foreign_keys=` между `groups`/`users` (две FK), + `Group.owner`/`Group.schedule_entries`, `User.owned_groups`, `ScheduleEntry.group`/`subject` |
| `backend/alembic/versions/fb9e1642b2b9_invite_codes_posting_policy_schedule_.py` | Ломающая миграция `4832d721fdac → fb9e1642b2b9`. Автогенерат + ручная доводка: названы все констрейнты (`uq_groups_invite_code`, `fk_groups_owner_user_id_users`, `fk_schedule_entries_group_id_groups`, `fk_schedule_entries_subject_id_subjects`), написан `downgrade` |
| `backend/app/crud.py` | Константы `INVITE_CODE_ALPHABET` (без похожих `O/0/I/1/L`), `INVITE_CODE_LENGTH=7`, `MAX_INVITE_CODE_ATTEMPTS=25`, `POSTING_POLICY_*`. Функции: `generate_invite_code`, `_generate_unique_invite_code`, `get_or_create_bare_user`, `create_group`, `join_group_by_code`, `user_can_post`, `set_member_can_post`, `set_posting_policy`, `grant_can_post_to_all_members`, `upsert_schedule_entry`, `list_schedule`. Удалены `get_or_create_group(chat_id)` и старая `get_or_create_user(…, group, …)`. Homework-функции не тронуты |

### Шаг 7 — API-слой поверх новой модели ✅
Схемы, роутеры и тесты приведены к модели Шага 6. `models.py` не трогался;
в `crud.py` добавлена ровно одна функция — `leave_group` (иначе сообщение
409 просило покинуть группу, а эндпоинта не было). Красный набор Шага 6
(22 падения) закрыт.

| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | `CreateGroupRequest` (`telegram_user_id`, `full_name`), `JoinGroupRequest` (+ `invite_code`), `LeaveGroupRequest` (`telegram_user_id`), `RegisterUserRequest`, `GroupOut` (`id`, `invite_code`, `posting_policy`), `UserOut` (`group_id: int | None`, `can_post`), `SetMemberPermissionRequest` (requester/target/can_post), `SetPolicyRequest` (requester/policy). `HomeworkCreate`: `telegram_chat_id` → `telegram_user_id`, убран `user_full_name`. `SubjectOut`/`HomeworkOut` без изменений |
| `backend/app/crud.py` | (Шаг 7 добавил только одну функцию, остальное — из Шага 6) `leave_group(session, telegram_user_id) -> bool`: нет юзера или `group_id` уже `NULL` → `False`; иначе `group_id = NULL`, `can_post = False`, `True`. Выход владельца не удаляет группу и не сбрасывает её `owner_user_id` — группа может остаться «осиротевшей», для MVP это осознанно |
| `backend/app/routers/groups.py` | `POST /groups` (создать группу+владельца; 409, если юзер уже в группе), `POST /groups/join` (404 при неверном коде), `POST /groups/leave` (404, если юзера нет / он не в группе; иначе `{"left": true}`), `GET /groups/me?telegram_user_id=` (404 без юзера/группы), `POST /groups/members/permission` (403 не-владельцу, 404 если target не в группе), `POST /groups/policy` (403 не-владельцу, 400 на невалидную политику; при `everyone` — `grant_can_post_to_all_members`), `POST /users/register`. Хелперы `_get_user_or_404`, `_require_owner` |
| `backend/app/routers/homework.py` | Резолвинг по `telegram_user_id` вместо `telegram_chat_id`: POST — 404 (нет юзера) / 400 (нет группы) / 403 (`user_can_post` == False); GET — та же резолюция юзера→группу, 404 без группы; toggle-completion резолвит юзера по `telegram_user_id` |
| `backend/app/main.py` | + `include_router(groups.router)` |
| `tests/unit/test_models.py` | 7 таблиц (+`schedule_entries`), unique `groups.invite_code`, unique `(group_id, weekday, subject_id)`, FK `groups.owner_user_id → users.id`, nullable `users.group_id`, связи `Group.owner`/`Group.schedule_entries`/`User.owned_groups`/`ScheduleEntry.*` |
| `tests/unit/test_crud.py` | Тесты групп/прав/расписания: `create_group` (владелец `can_post=True`, уникальный код), `join_group_by_code` (успех, None на неверный код, замещение членства), `user_can_post` (владелец — всегда True; остальные — по флагу; без группы — False), `set_member_can_post`, `leave_group` (успех + сброс `can_post`; выход владельца не трогает группу; `False`, если юзера нет / не в группе), `set_posting_policy` (ValueError), `grant_can_post_to_all_members`, `upsert_schedule_entry` (идемпотентность), `list_schedule` (порядок). Homework-тесты переведены на `create_group` |
| `tests/integration/conftest.py` | Общая фикстура `client` (override `get_db` на SQLite) — вынесена из `test_homework_api.py`, чтобы пользоваться обоими API-тестами |
| `tests/integration/test_homework_api.py` | Фикстура `owner_client` (создаёт группу → владелец с правом публикации), `telegram_user_id` вместо `telegram_chat_id` везде; + 400 без группы, 404 неизвестный юзер, 403 без права публикации, 404 на GET без группы |
| `tests/integration/test_groups_api.py` | Новый: создание группы и код; повторный POST /groups → 409 с кодом текущей группы; `POST /groups/leave` → 200, затем `GET /groups/me` → 404 и повторное создание группы снова проходит; выход участника не удаляет группу владельца; 404 на leave для неизвестного юзера / юзера без группы; создание «с нуля» (юзер без группы) разрешено; join по коду (право по политике; 404 на неверный код); `GET /groups/me` (404 без юзера/группы); owner выдаёт право → участник публикует (до выдачи 403); не-owner → 403 на permission/policy; 404 на неизвестный target; `everyone` → публикуют все участники; 400 на невалидную политику; `/users/register` |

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
- **`get_or_create_user` обновляет `full_name`/`group_id`** у существующего пользователя, если пришли новые данные. *(Устарело в Шаге 6: функция заменена на `get_or_create_bare_user` + явное управление членством в `join_group_by_code`.)*
- **Retry вынесен в общий декоратор `_retry_transient`**: парсер ДЗ и проверка дубликатов используют одну retry-политику (3 попытки, экспоненциальная задержка, только 503/429), код не дублируется.
- **Дедуп только для заданий с определённым предметом**: `get_recent_homework_for_subject` с `subject_id=None` сразу возвращает `[]`, чтобы не сравнивать задания без предмета.
- **Пустые candidates → LLM не вызывается**: экономия токенов и латентности на первом задании по предмету.
- **Защита от галлюцинации в `check_duplicate`**: `duplicate_of_id`, которого нет среди candidates, трактуется как `None`.
- **`is_duplicate` — поле ответа, не БД**: флаг выставляется только в ответе POST при дедупе; `GET /homework` всегда отдаёт `false` (схема `HomeworkOut`).
- **Интеграционные тесты изолируют LLM по умолчанию**: autouse-фикстура `_no_real_llm` мокает `check_duplicate`, чтобы POST не уходил в сеть.

### Шаг 6 — архитектурные решения

- **`invite_code` — пропуск в группу, поэтому `secrets.choice`, а не `random`**: алфавит `ABCDEFGHJKMNPQRSTUVWXYZ23456789` (7 симв.) исключает похожие `O/0`, `I/1/L`, чтобы код не путали при ручном вводе. `_generate_unique_invite_code` ретраит при коллизии (`MAX_INVITE_CODE_ATTEMPTS=25`), затем честно падает `RuntimeError`, а не зацикливается.
- **Владелец группы — это роль, а не флаг юзера**: `Group.owner_user_id` (FK на `users`) вместо прежнего `is_starosta`. Право публикации — отдельный `User.can_post`; `user_can_post` = владелец **или** `can_post`.
- **Модель «один юзер — одна группа»**: `User.group_id` теперь nullable (юзер существует раньше группы), а `join_group_by_code` **всегда** перезаписывает `group_id`, замещая старое членство. Владение группой при этом не теряется: `owner_user_id` остаётся за юзером, даже если он ушёл в другую группу.
- **`can_post` при вступлении зависит от политики**: `join_group_by_code` ставит `can_post = (posting_policy == "everyone")`; `grant_can_post_to_all_members` — массовая выдача всем текущим участникам; `set_posting_policy` валидирует значение и бросает `ValueError` (в т.ч. на несуществующую группу).
- **Две FK между `groups` и `users` → обязательный `foreign_keys=`**: без него SQLAlchemy не может выбрать join-путь (`users.group_id` и `groups.owner_user_id`). Указан явно в `Group.users`/`Group.owner` и `User.group`/`User.owned_groups`; `configure_mappers()` проходит.
- **FK-цикл `groups ↔ users` ломает линейный `DELETE`**: очистка таблиц ни в каком порядке не проходит (удаление `groups` рушится о `users.group_id`, удаление `users` — о `groups.owner_user_id`). Для сброса нужен `TRUNCATE ... CASCADE`.
- **Миграция не содержит `DELETE` и не переносит данные**: инвайт-код и владельца группы нельзя синтезировать из старого `chat_id` без бизнес-логики. На деве применяется на **чистую** БД (пересоздание `docker compose down -v`), а не поверх старых строк — так решили вместо встраивания `DELETE` в апгрейд.
- **`weekday` — 0 = понедельник, 6 = воскресенье**; диапазон не проверяется констрейнтом в БД (валидация — задача сервисного слоя, как и у `posting_policy`).
- **CRUD так же без `commit()`**: везде только `flush()`, коммит остаётся за роутерами (конвенция Шага 4).
- **Проверка прав — в роутере, а не в CRUD**: `_require_owner` (403) и `user_can_post` (403) вызываются из `routers/groups.py` / `routers/homework.py`, CRUD остаётся «глупым». Это то самое «проверка прав на уровне сервиса» из плана, но пока на уровне HTTP-слоя.
- **Повторное создание группы для юзера, уже состоящего в группе — 409** с сообщением «вы уже состоите в группе `<invite_code>`, сначала покиньте её» (роутер получает текущую группу юзера через его `group_id`, чтобы показать код). Создать новую можно только когда `group_id IS NULL`.
- **`POST /groups/join` возвращает 404 с текстом кода**, а не 400: код — это ресурс, которого нет.
- **Выход из группы (`POST /groups/leave` / `crud.leave_group`) не удаляет группу**, даже если выходит владелец: `owner_user_id` сохраняется, группа может остаться «осиротевшей» без активного владельца. Для MVP осознанно не усложняем (нет передачи владения/каскадного удаления). `leave_group` возвращает `False` вместо исключения — 404 формирует роутер.
- **`GET /homework` теперь 404, а не пустой список** при неизвестном юзере/без группы: раньше `?telegram_chat_id=` на несуществующий чат отдавал `[]`. Явная ошибка честнее. ⚠️ **Для Шага 8 (бот): этот 404 — технический ответ API, бот должен его перехватывать и показывать дружелюбное «вы ещё не в группе» вместо «User is not in a group».**
- **Фикстура `client` переехала в `tests/integration/conftest.py`**: два API-теста (`homework`, `groups`) используют один и тот же override `get_db`.
- **`test_starosta_claim.py` не найден в репозитории** (ни в рабочем дереве, ни в истории git) — удалять было нечего; сущности «староста по секретному коду» в коде не осталось ещё с Шага 6.

## Текущий статус

- Контейнер `miracle-postgres` (PostgreSQL 15.19) пересоздан с нуля, миграции `4832d721fdac` + `fb9e1642b2b9` применены на чистую БД, `alembic check` — без расхождений; `downgrade -1` → `upgrade head` проходят чисто.
- Live-Postgres smoke (create_group / join / замещение членства / upsert расписания) пройден; констрейнты `uq_groups_invite_code` и `uq_schedule_entries_*` реально ловятся как `IntegrityError`. БД после smoke очищена.
- Красный набор Шага 6 (22 падения) закрыт в Шаге 7: API-слой, схемы и тесты приведены к новой модели.
- `pytest tests -q` → **81 passed** (units: models/crud/parser; integration: homework, groups — включая жизненный цикл группы: создать → join → права → policy → leave).
- Версии: SQLAlchemy 2.1.0, Alembic 1.20.0, google-genai 2.25.0, tenacity 9.1.4.

## Что дальше (предложение)

0. **Шаг 8 — хендлеры бота (следующий)**: `/start`, регистрация, создание группы и
   присоединение по инвайт-коду, публикация ДЗ с проверкой `can_post`, вывод списка
   по предметам. API-слой уже готов и покрыт тестами — бот ходит в него.
1. **Эндпоинты расписания** (`ScheduleEntry` в модели есть, CRUD `upsert_schedule_entry`/
   `list_schedule` готовы, HTTP-роутера пока нет).
2. **Персистенция `needs_clarification`/`clarification_question`** — новая Alembic-миграция, чтобы `GET /homework` отдавал реальные значения.
3. **Сопоставление предметов** с существующими в группе (нормализация, не плодить дубли).
4. **Уточняющий диалог** при `needs_clarification=True`.
5. **Вложения** (фото/документы) — сохранение Telegram file_id.
6. **Интеграционные тесты** полного pipeline создания ДЗ (сейчас LLM замокан).

> Пункты 1–6 — предложение по декомпозиции; порядок и состав уточняются перед реализацией (правило «один шаг за раз»).
