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

### Шаг 8.1 — HTTP-клиент бота к бэкенду ✅
Тонкий async-клиент поверх `httpx.AsyncClient`: единственная точка, откуда бот
ходит в API. Хендлеры и `bot/main.py` этим шагом не трогались — они ходят в
этот модуль дальше (8.2–8.4).

| Файл | Что делает |
|---|---|
| `requirements.txt` | + `httpx` (раньше был только транзитивно через fastapi) |
| `bot/config.py` | + `backend_url: str = "http://localhost:8000"` |
| `.env.example` | + `BACKEND_URL=http://localhost:8000` |
| `bot/api_client.py` | `ApiError(status_code, detail)` — поднимается на любой не-2xx. `get_client()`/`close_client()`: один общий ленивый `httpx.AsyncClient(base_url=settings.backend_url)`. `_request(method, path, allowed_statuses=…, **kwargs)` — общая обёртка + `_extract_detail` (поле `detail` из FastAPI, иначе сырой текст). Функции: `register_user`, `create_group` (409 наверх), `join_group` (404 наверх), `get_my_group` (**404 → None**), `leave_group` (True/False), `set_member_permission`, `set_policy`, `post_homework` (403/400 наверх), `list_homework` (**404 → None**), `toggle_completion` |
| `tests/unit/test_bot_api_client.py` | Новый: monkeypatch `httpx.AsyncClient.get/post` (respx в проекте нет), `@pytest.mark.anyio` + локальная фикстура `anyio_backend="asyncio"` (trio не установлен). Кейсы: `get_my_group` None/404 и dict/200; `create_group` → ApiError(409) с `detail` из тела; `post_homework` → ApiError(403) как есть; успешный POST возвращает распарсенный dict и верный payload; `_extract_detail` на не-JSON теле; `join_group` → 404; порядок аргументов `(telegram_user_id, full_name, invite_code)`; `leave_group` True/False; `list_homework` None/список; путь и params у `toggle_completion`; payload'ы `set_policy`/`set_member_permission` |

### Шаг 8.2 — онбординг бота (создание группы, вступление по коду, deep-link, выход) ✅
Онбординг пользователя: `/start` (обычный и deep-link с инвайт-кодом), создание группы инлайн-кнопкой,
ввод инвайт-кода текстом через FSM, выход из группы `/leave` с подтверждением. Бэкенд расширен схемой
`GroupStatusOut`, чтобы бот сразу получал роль и права пользователя в группе.

| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | `GroupStatusOut` (`id`, `invite_code`, `posting_policy`, `is_owner`, `can_post`). Устаревший `GroupOut` удалён |
| `backend/app/routers/groups.py` | Эндпоинты `POST /groups`, `POST /groups/join`, `GET /groups/me` переведены на `GroupStatusOut`. Хелпер `_to_group_status(session, user, group)` |
| `tests/integration/test_groups_api.py` | Проверка полей `is_owner` и `can_post` при создании, вступлении, смене политики (`everyone`) и выдаче прав |
| `bot/states.py` | Новый: FSM-состояния `OnboardingStates` с состоянием `waiting_for_code` |
| `bot/keyboards.py` | Новый: инлайн-клавиатура `onboarding_keyboard()` («Создать группу» / `onboarding:create`, «Присоединиться по коду» / `onboarding:join`), `leave_confirmation_keyboard()` («Да, выйти» / `leave:confirm`, «Отмена» / `leave:cancel`) |
| `bot/handlers/start.py` | Новый: `/start` (регистрация пользователя, deep-link join, статус текущей группы, 404 на устаревший код); callback `onboarding:create` (создание, 409 с показом текущей группы); callback `onboarding:join` (перевод в FSM); хендлер текста в `waiting_for_code` (нормализация `upper()`, сохранение FSM при 404); `/leave` + подтверждение/отмена; `format_group_status` с deep-link ссылкой через `bot_username` |
| `bot/main.py` | Минимальные правки: добавлен `MemoryStorage` в `Dispatcher`, подключён роутер `start_handlers.router`, получение `me = await bot.get_me()` и передача `bot_username=me.username` в `dp.start_polling` |
| `tests/unit/test_bot_start_handler.py` | Новый: 11 тестов на `FakeSession` aiogram и замоканном `bot.api_client` (все ветки `/start`, deep-link, create, 409, FSM ввод кода, 404 с сохранением состояния, `/leave`, отмена) |

### Шаг 8.3 — приём ДЗ ботом + `/list` ✅
Бот принимает свободный текст как задание и отдаёт список по предметам.
Бэкенд не менялся; в `bot/main.py` добавлен только `include_router` нового
роутера после `start.py`.

| Файл | Что делает |
|---|---|
| `bot/formatting.py` | Новый, чистые функции без сети и Telegram. `format_homework_list(items, telegram_user_id, limit=30) -> (text, InlineKeyboardMarkup | None)`: группировка по `subject` (порядок — как в ответе бэкенда, т.е. уже отсортирован), `subject=None` → «Без предмета» и всегда последней; сквозная нумерация `N. описание`, ` до дд.мм` при наличии дедлайна, ` ✅` если `user_id` в `completed_by`; всё от LLM/юзера прогнано через `html.escape`. Кнопка на задание по одной в строке, подпись `✅ N. описание[:30]` / `↩️ N. …` для выполненного, `callback_data="toggle:<id>"`. Больше `limit` → первые `limit` + «Показаны первые N из M». Пусто → «Заданий пока нет.» без клавиатуры. Хелпер `format_deadline` (ISO-строка/`date`/`datetime` → `дд.мм`, мусор/None → None) |
| `bot/handlers/homework.py` | Новый роутер. Текст: `F.chat.type == PRIVATE` + `StateFilter(None)` + `F.text` + собственный фильтр «не команда» (иначе `Command`-хендлеры не успевали отработать), перед `post_homework` — `send_chat_action(typing)`. Ответы: `needs_clarification` → текст с вопросом и «сохранено без предмета»; `is_duplicate` → «Похоже, это уже было: …»; иначе «Записал: [предмет] описание. Срок: дд.мм»/«Срок не указан». `ApiError`: 404 → «Сначала нажмите /start»; 400 → «Вы ещё не в группе.» + `onboarding_keyboard()`; 403 → «нет права добавлять задания»; ≥500 → «сервис временно недоступен» + `logging.warning`; прочее → «Что-то пошло не так» + лог; `httpx.ConnectError/TimeoutException` → «сервис временно недоступен» + лог. Не-текст в private без состояния → «Пока принимаю только текст». `/list`: `list_homework`, `None` → «Вы ещё не в группе.» + онбординг-клавиатура, иначе `format_homework_list` с `parse_mode=HTML`. Callback `toggle:<id>`: `toggle_completion` → `list_homework` → `edit_message_text` (HTML), `TelegramBadRequest` «message is not modified» глотается, `answer()` «Отмечено ✅»/«Отметка снята», `ApiError 404` → `answer("Задание не найдено", show_alert=True)` |
| `bot/main.py` | Подключён `homework_handlers.router` после `start_handlers.router` (порядок важен: онбординг-команды перехватываются первыми) |
| `tests/unit/conftest.py` | Новый: общие заглушки для тестов бота — `FakeSession(BaseSession)` (логирует `SendMessage`/`EditMessageText`/`AnswerCallbackQuery`/`SendChatAction`, опция `edit_error` для `TelegramBadRequest`), фикстуры `session_fake`/`bot`, session-scoped `dp` с обоими роутерами, `_clear_fsm` (autouse), хелперы `make_message`/`make_callback`/`feed_message`/`feed_callback` |
| `tests/unit/test_bot_start_handler.py` | Переписан на общие заглушки из conftest (убрано дублирование `FakeSession`/`dp`) — 11 тестов без изменений логики |
| `tests/unit/test_bot_formatting.py` | Новый, 11 тестов: группировка и сквозная нумерация, «Без предмета» последней, пусто без клавиатуры, `до дд.мм`, ✅ только у своего задания, `callback_data`, экранирование `<b>&x`, лимит + счётчик, длинные описания (текст 100 + «…», кнопка короче), 200×500 символов остаются ≤ 4096, варианты `format_deadline` |
| `tests/unit/test_bot_homework_handler.py` | Новый, 21 тест: успех со сроком и без, clarification, дубль, `ApiError` 404/400/403/500, `ConnectError`, `waiting_for_code` не публикует, `/unknown` не публикует, групповой чат игнорируется, не-текст, `/list` без группы и с заданиями, toggle (правка сообщения, «Отметка снята», 404-алерт, глотание «message is not modified», проброс прочих `TelegramBadRequest`), состояние не остаётся |

### Шаг 8.4а — список участников группы (бэкенд) ✅
Эндпоинт, из которого бот сможет показать владельцу состав группы и выдать право
публикации. Бот в этом подшаге не тронут — он подключится к эндпоинту в 8.4б.

| Файл | Что делает |
|---|---|
| `backend/app/crud.py` | + `list_group_members(session, group_id) -> list[User]`: один `JOIN groups`, порядок — `CASE` «владелец первым», затем `created_at`, затем `id` (у SQLite `CURRENT_TIMESTAMP` секундная точность: без добивки по `id` порядок был бы недетерминированным) |
| `backend/app/schemas.py` | + `MemberOut` (`telegram_user_id`, `full_name`, `is_owner`, `can_post`) |
| `backend/app/routers/groups.py` | + `GET /groups/members?telegram_user_id=`: 404, если юзера нет или он не в группе; 403, если он не владелец своей группы (`_require_owner`); иначе `list[MemberOut]` в порядке из CRUD. `can_post` — фактическое право (флаг **или** владелец) |
| `tests/unit/test_crud.py` | + 2 теста: владелец первым даже при более позднем `created_at`, остальные по `created_at`; состав ограничен своей группой и не содержит вышедших |
| `tests/integration/test_groups_api.py` | + 5 тестов: владелец видит полный состав с ролями и `can_post`; выданное право появляется в списке; участник → 403; юзер без группы → 404; неизвестный юзер → 404 |

### Шаг 8.4б — `/members` и политика публикации (бот) ✅
Владелец видит состав группы и управляет правами прямо из бота: кнопка на
участника выдаёт/снимает право публикации, нижняя кнопка переключает политику
для новых участников. Бэкенд не менялся; в `bot/main.py` добавлен только
`include_router` после `homework.py`.

| Файл | Что делает |
|---|---|
| `bot/api_client.py` | + `list_members(telegram_user_id)` → `list[dict]` (None при 404): `GET /groups/members`; 403 (не владелец) пробрасывается как `ApiError` |
| `bot/formatting.py` | + `format_members(members, posting_policy, limit=30) -> (text, InlineKeyboardMarkup)`: нумерованный список (имя через `html.escape`, `full_name=None` → «Участник <id>»), владелец помечен «(владелец)» и кнопки не получает; на каждого остального кнопка «✅ имя» / «🚫 имя» (имя до 30 символов + «…») с `callback_data="perm:<id>:<новое значение>"`; внизу кнопка политики (`owner_only` → «Новым участникам: разрешить добавлять» / `policy:everyone`, `everyone` → «Новым участникам: запретить» / `policy:owner_only`); в тексте строка «Новые участники сразу могут добавлять задания: да/нет»; больше `limit` → «Показаны первые N из M». Клавиатура непустая всегда — кнопка политики есть даже без участников |
| `bot/handlers/members.py` | Новый роутер. `/members`: `get_my_group` → `None` → «Вы ещё не в группе.» + `onboarding_keyboard()`; `list_members` → 403 → «Эта команда только для владельца группы.»; иначе `format_members` с `parse_mode=HTML`. Callback `perm:<id>:<0/1>`: `set_member_permission`, при выдаче (1) участнику уходит «Владелец разрешил вам добавлять задания» (`callback.bot.send_message`, ошибки отправки глотаются), затем `edit_text` с перерисовкой. Callback `policy:<значение>`: `set_policy` + перерисовка. `TelegramBadRequest` «message is not modified» игнорируется, `ApiError` 403 → `answer("Только для владельца", show_alert=True)`; `httpx.ConnectError/TimeoutException` → «Сервис временно недоступен» |
| `bot/main.py` | Подключён `members_handlers.router` после `homework_handlers.router` |
| `tests/unit/test_bot_api_client.py` | + тест `list_members`: 404 → `None`, 200 → список, 403 → `ApiError`, путь и params |
| `tests/unit/test_bot_formatting.py` | + 8 тестов `format_members`: владелец помечен и без кнопки, `callback_data` несёт новое значение, `full_name=None` → «Участник <id>», экранирование HTML в тексте, обе политики (текст + кнопка), лимит и счётчик, обрезка длинного имени только в подписи кнопки |
| `tests/unit/test_bot_members_handler.py` | Новый, 10 тестов: `/members` у владельца (HTML + состав), у участника (403), без группы (онбординг, состав не запрашивается), `ConnectError`; `perm:…:1` — выдача + уведомление + перерисовка, `perm:…:0` — снятие без уведомления, 403 → алерт без правки сообщения, ошибка уведомления проглочена; `policy:everyone` — смена + перерисовка, «message is not modified» проглочен |
| `tests/unit/conftest.py` | Роутер `members` добавлен в общий `dp`; в `FakeSession` добавлен `send_error` (падение `SendMessage`) — по образцу `edit_error` |

### Шаг 8.4в — финальная сборка бота ✅
Запуск/остановка бота, меню команд, глобальный обработчик ошибок и документация.
Бэкенд не тронут. Заодно закрыты оставшиеся пункты техдолга по боту: подключён
`close_client()`, убран мёртвый `STAROSTA_SECRET_CODE`, исправлено экранирование
подписей инлайн-кнопок.

| Файл | Что делает |
|---|---|
| `bot/main.py` | `logging.basicConfig` (INFO, формат со временем, уровнем и именем логгера). Роутеры: `errors` (у ошибок отдельный канал, подключается первым), затем `start`, `members`, `homework`. `setup_bot_commands(bot)` — `set_my_commands` для `/start` «Начало», `/list` «Список заданий», `/leave` «Выйти из группы», `/members` «Участники и права» со `scope=BotCommandScopeAllPrivateChats()`. На старте: `bot.get_me()` один раз → `bot_username` в workflow_data (через `start_polling`), `api_client.ping_backend()` (False → только `logger.warning`, бот не падает). Polling: `dp.start_polling(bot, bot_username=…, allowed_updates=dp.resolve_used_update_types())`. В `finally` — `api_client.close_client()` и `bot.session.close()` |
| `bot/api_client.py` | + `ping_backend() -> bool`: `GET /health`; `httpx.HTTPError` и любой не-2xx ответ → `False` (на старте это проверка, а не ошибка) |
| `bot/handlers/errors.py` | Новый роутер `@router.errors()`: `logger.error(..., exc_info=exception)` — стек в лог; затем ответ пользователю «Что-то пошло не так, попробуйте позже» (`callback.answer(show_alert=True)` для колбэка, `message.answer` для сообщения). Падение самой отправки только логируется; возвращает `True` — ошибка обработана, повторно не поднимается |
| `bot/formatting.py` | Подпись инлайн-кнопки больше не экранируется: Telegram не разбирает HTML в тексте кнопок, поэтому `&` показывается как `&`, а не как `&amp;` (закрыт пункт техдолга) |
| `.env.example` | Убран мёртвый ключ `STAROSTA_SECRET_CODE` |
| `README.md` | Порядок запуска (docker compose → alembic upgrade head → uvicorn → бот), отдельный шаг миграций, таблица команд бота и описание проверки `/health` на старте |
| `tests/unit/conftest.py` | Тестовый `dp` — это `bot.main.dp`: aiogram запрещает привязывать модульные роутеры ко второму `Dispatcher`, поэтому тесты идут через боевую сборку. `FakeSession` пишет `SetMyCommands` и `close()` |
| `tests/unit/test_bot_main.py` | Новый, 4 теста: `setup_bot_commands` (4 команды + приватный scope), закрытие httpx-клиента и сессии Telegram при остановке, старт при недоступном бэкенде (`allowed_updates` = message/callback_query), падение без токена |
| `tests/unit/test_bot_errors_handler.py` | Новый, 3 теста: ошибка на сообщении → текст пользователю + стек в логе, ошибка в колбэке → алерт, невозможность ответить не роняет polling |
| `tests/unit/test_bot_api_client.py` | + 3 теста `ping_backend` (200 → True, сетевая ошибка → False, 500 → False); в `_Recorder` добавлен `queue_error` для имитации сетевого сбоя |
| `tests/unit/test_bot_homework_handler.py` | Тест про неожиданный `TelegramBadRequest` переписан: его теперь ловит глобальный обработчик, наружу исключение не летит |
| `tests/unit/test_bot_formatting.py` | Тест экранирования обновлён под новое поведение подписи кнопки |

### Шаг 9.1 — точность определения предмета (бэкенд, LLM) ✅
Модель сужала предмет до вузовской специализации («математика» → «Математический
анализ»): сначала сама придумывала узкое название из «матан», а промпт требовал
переиспользовать написание из `known_subjects`. Приложение для школьников и
студентов, поэтому общий предмет сужать нельзя. Бот не тронут.

| Файл | Что делает |
|---|---|
| `backend/app/llm/parser.py` | `_build_system_prompt`: предмет — в общепринятой ОБЩЕЙ форме и каноническом написании (первая буква заглавная), «как назвал пользователь, но без сужения»; «НЕ сужай и НЕ достраивай» с раскрытием разговорных названий («математика»/«матан» → «Математика», «русский» → «Русский язык», «физра» → «Физкультура»); вузовские специализации — только если пользователь назвал их сам; `known_subjects` объявлен подсказкой ТОЛЬКО про написание и **не влияет на выбор** предмета, с явным контрпримером «наличие в списке 'Математический анализ' не превращает 'матан' в 'Математический анализ'»; 4 примера «вход → subject» прямо в промпте. Правила про `subject=null` + `needs_clarification=true` и про `deadline` не тронуты |
| `backend/app/crud.py` | + `_canonical_subject_name`: trim + заглавная первая буква, остальные буквы НЕ трогаются (иначе «ОБЖ» → «Обж»). `get_or_create_subject`: сопоставление без учёта регистра и лишних пробелов, возвращается существующий предмет (с его написанием); имя из одних пробелов предметом не считается → `None`. Сравнение делается в Python, а не SQL `lower()`: встроенный `lower()` в SQLite не знает кириллицы и молча ломал бы тесты |
| `tests/unit/test_crud.py` | + 4 теста: «  математика  » находит «Математика» и возвращает её написание; новое имя канонизируется («  физика  » → «Физика»), а «ОБЖ» не превращается в «Обж»; «Математика» и «Математический анализ» не сливаются; имя из пробелов → `None` без создания предмета |
| `tests/unit/test_parser.py` | + 1 тест по ключевым подстрокам промпта: `known_subjects` попадает в `system_instruction` и правила обобщения на месте («ОБЩЕЙ форме», «НЕ сужай», «ТОЙ ЖЕ общности», «более узкое название, верни общее», контрпример про «матан»), 3 примера «вход → subject», прежние правила (`subject=null`, `needs_clarification=true`, `deadline=null`, сегодняшняя дата) не потеряны |

Живой smoke на реальном Gemini (не тест — тесты в сеть не ходят): «математика стр 5» →
`Математика`, «матан номер 5 и 6 до пятницы» → `Математика` (deadline — пятница),
«русский упражнение 12» → `Русский язык`, «физра» → `Физкультура`, «машина» →
`subject=null` + `needs_clarification=true`; ключевые фразы прогнаны по 3 раза —
ответ стабилен. На живой БД вставка «математика стр 5» и повторная «  математика  »
дали один и тот же `subject_id` («Математика», одна новая строка вместо двух),
`get_or_create_subject('МАТЕМАТИКА')` — тот же id; предмет id=1 «Математический анализ»
не переименован и не тронут (проверка шла в транзакции с откатом). Первый прогон
(до усиления промпта) давал «матан» → «Математический анализ» — поэтому в промпт
добавлен явный контрпример.

> ⚠️ Smoke 9.1 покрывал только фразы про УЖЕ известные предметы. Регрессию на
> **новом** предмете нашёл живой чек 9.2 — см. ниже; исправлено там же.

### Шаг 9.2 — черновик ДЗ вместо немедленной записи (бэкенд, API) ✅
Раньше `POST /homework` писал задание в БД **до** ответа пользователю, поэтому мусор
(«машина», «Говно») оседал в списке, даже когда модель просила уточнение. Разбор и
сохранение разделены: `POST /homework/draft` только разбирает и ничего не пишет,
`POST /homework` сохраняет **подтверждённый** черновик и LLM не вызывает вообще.
Бот в этом шаге не тронут (перевод бота — 9.3).

| Файл | Что делает |
|---|---|
| `backend/app/llm/parser.py` | + необязательный `clarifications: list[str] \| None` у `parse_homework_text` (порядок: `…, clarifications, client`); `_build_clarifications_block` дописывает в конец системного промпта исходное сообщение и нумерованные уточнения + правило «учитывай ВМЕСТЕ, уточнение может быть неполным (только предмет или только дата)». Пустой список/None → промпт ровно как раньше. **Плюс исправление регрессии 9.1**: возвращена фраза «Список предметов группы НЕ закрытый: если предмет новый — верни его в разумной короткой форме, а не отказывайся» (см. ниже) |
| `backend/app/schemas.py` | `HomeworkCreate` удалён. + `HomeworkDraftRequest` (`telegram_user_id`, `raw_text`, `clarifications: list[str] = []`), `HomeworkDraftOut` (поля разбора + `is_duplicate` + `duplicate_description`), `HomeworkConfirmRequest` (`telegram_user_id`, `raw_text`, `subject`, `description`, `deadline`, `duplicate_of_id`) |
| `backend/app/crud.py` | Сравнение предметов вынесено в `_normalize_subject_name`; + `find_subject_by_name(session, group_id, name)` — read-only поиск с тем же регистронезависимым сравнением (черновику нельзя создавать предметы). `get_or_create_subject` теперь использует их, логика сравнения осталась одна |
| `backend/app/routers/homework.py` | + `_resolve_posting_user` (404/400/403, общий для draft и confirm) и `_known_subjects`. + `POST /homework/draft`: разбор с уточнениями → `find_subject_by_name` (не `get_or_create_subject`!) → кандидаты на дубликат → `check_duplicate` → `HomeworkDraftOut`. **Ни `commit`, ни `flush`, ни создания предмета.** `POST /homework` переписан на confirm: проверки те же, LLM не вызывается, `duplicate_of_id` из своей группы → возврат существующего с `is_duplicate=True`, иначе `crud.create_homework` и `HomeworkOut` с `needs_clarification=False`/`clarification_question=None`. `GET /homework` и toggle не менялись |
| `tests/integration/test_homework_api.py` | Переписан под новый контракт (20 тестов вместо 12): draft отдаёт поля разбора и **не меняет счётчики** `homework_items`/`subjects`; отдельный тест прямым вызовом эндпоинта проверяет, что черновик не делает даже `flush` (через TestClient flush без commit не виден — сессия закрывается с откатом); draft передаёт `known_subjects` и `clarifications` в парсер; draft отдаёт `is_duplicate` + `duplicate_description`; confirm создаёт запись и не вызывает парсер (мок-«взрыватель»); confirm с `duplicate_of_id` не создаёт вторую запись; `duplicate_of_id` из чужой группы и несуществующий — создают новую; 404/400/403 на draft и на confirm; обычный путь — draft → confirm |
| `tests/integration/test_groups_api.py` | Тесты прав/политики постили ДЗ по старому контракту — переведены на helper `_confirm_homework` (полное тело: FastAPI валидирует его до проверки прав, неполное дало бы 422 вместо 403/200). Моки `parse_homework_text`/`check_duplicate` из них убраны: confirm в LLM не ходит, моки стали бы ложным сигналом |
| `tests/unit/test_parser.py` | + 4 теста: уточнения и исходное сообщение попадают в промпт (нумерованный список + правило «ВМЕСТЕ» + допустимость неполного уточнения); `None` и `[]` не добавляют блок уточнений; блок дописывается в конец, не ломая основные правила; `client` остаётся инъектируемым по имени после смены порядка параметров |

**Регрессия 9.1, найденная живым чеком 9.2 (исправлена здесь).** Правка 9.1 удалила из
промпта фразу «Если предмет новый — верни его в разумной короткой форме», и модель стала
считать список предметов закрытым: на реальной группе (6 предметов) «астрономия доклад про
планеты», «ОБЖ параграф 3», «черчение задание 12» давали `subject=null` +
`needs_clarification=true` с вопросом «астрономия не входит в список изучаемых вами
дисциплин». Контрольный A/B на живом Gemini (по 3 прогона на фразу, тот же список
предметов): промпт как в коде — **3/3 отказа** на каждой фразе, промпт с возвращённой
фразой — **0/3** и корректные `Астрономия` / `ОБЖ` / `Черчение`. То есть новый предмет
было невозможно добавить вообще. Smoke 9.1 этого не поймал: все его фразы были про уже
известные предметы. Фраза возвращена в промпт, правило закреплено тестом.

Живой чек 9.2 на Postgres (реальный HTTP через запущенный uvicorn, не тест): 7 черновиков
(включая новый предмет и уточнения) — счётчики `homework_items`=22 и `subjects`=6 не
изменились, список предметов не изменился; затем confirm создал ровно одну запись
(`homework_items` 22→23, `subjects` 6→7, новый предмет «Геометрия»). Поведение 9.1 при
этом сохранилось: «математика стр 5» → `Математика`, «матан номер 5 и 6 до пятницы» →
`Математика` (не «Математический анализ»), «машина» → `subject=null` +
`needs_clarification=true`, «стр 5» + `["это математика", "до пятницы"]` → `Математика` с
дедлайном-пятницей. «физра» теперь даёт «Физическая культура» — то есть написание
существующего предмета из группы (раньше, когда такого предмета в группе не было, —
«Физкультура»): это и есть нужное поведение 9.1. Старый payload бота (`raw_text` без
черновика) на `POST /homework` даёт **422** (`subject`, `description` — Field required) —
бот сломается до 9.3, это ожидаемо и записано в техдолг.

### Шаг 9.3 — диалог подтверждения ДЗ (бот) ✅
Бот переведён на контракт 9.2: свободный текст больше не сохраняется сразу, а
показывается предпросмотр («Понял так: …») с тремя кнопками — сохранить, уточнить,
отменить. Это закрывает баг «в список попадает всё подряд»: до подтверждения в БД не
появляется ничего. Бот переведён на контракт 9.2; в бэкенде тронуты только два места —
поле `duplicate_of_id` в ответе черновика (см. ниже), без которого защита от дублей в
подтверждении не работала.

| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | `HomeworkDraftOut` + `duplicate_of_id: int \| None = None` — id существующего задания, если черновик оказался дубликатом |
| `backend/app/routers/homework.py` | `draft_homework_endpoint` заполняет `duplicate_of_id` из найденного кандидата (`existing.id`), а не только флаг и описание |
| `bot/keyboards.py` | + `homework_confirmation_keyboard()`: ряд 1 — «✅ Всё верно» (`hw:confirm`) и «❌ Отменить» (`hw:cancel`), ряд 2 — «🔄 Уточнить» (`hw:clarify`). + `empty_keyboard()`: явная пустая клавиатура, чтобы убрать кнопки у уже обработанного черновика |
| `bot/states.py` | + `HomeworkStates.confirming` и `HomeworkStates.waiting_for_clarification` |
| `bot/formatting.py` | + `format_homework_draft(draft)`: «Понял так:» + «Предмет:» (или «предмет не определён»), «Задание:», «Срок:» (или «не указан»), вопрос модели при `needs_clarification`, «Похоже, это уже было: …» при `is_duplicate`. Всё от LLM экранируется, описание обрезается до экранирования (как в остальных форматтерах) |
| `bot/api_client.py` | `post_homework` удалён; + `draft_homework(telegram_user_id, raw_text, clarifications)` → `POST /homework/draft` (пустой список уточнений, если не передан) и `save_homework(telegram_user_id, raw_text, subject, description, deadline, duplicate_of_id)` → `POST /homework`. `ApiError` 404/400/403 пробрасываются как есть |
| `bot/handlers/homework.py` | Свободный текст вне FSM → `_start_draft`: `draft_homework` → `state.set_state(confirming)` + `update_data(raw_text, clarifications, draft)` → сообщение с `format_homework_draft` и клавиатурой подтверждения. `hw:confirm` → `save_homework` полями черновика → `state.clear()` → правка сообщения («Записал: …» / «Это задание уже есть: …»). `hw:clarify` → `set_state(waiting_for_clarification)` + «Напишите уточнение: …». Текст в этом состоянии → уточнение добавляется в список → повторный `draft_homework` с ИСХОДНЫМ текстом и всеми уточнениями → новый предпросмотр. `hw:cancel` → `state.clear()` + «Отменено, задание не записано». Кнопка без черновика в FSM → алерт «Это подтверждение устарело, отправьте задание заново». Обработка ошибок вынесена в общий `_api_error_text` (404/400/403/≥500/прочее) и переиспользуется сообщениями и колбэками |
| `tests/integration/test_homework_api.py` | (в рамках 9.3) + `test_confirm_with_draft_duplicate_id_does_not_create_second_row` — сквозной путь бота: черновик-дубликат → confirm с его же id возвращает существующую запись, счётчики не растут; в тесте дубликата проверяется `duplicate_of_id` |
| `tests/unit/test_bot_homework_handler.py` | Переписан (34 теста): текст даёт предпросмотр и **не вызывает `save_homework`**; подтверждение сохраняет поля черновика, чистит состояние, убирает кнопки; дубликат → «Это задание уже есть»; `duplicate_of_id` из черновика уходит в confirm; `hw:clarify` → приглашение и повторный разбор с исходным текстом и уточнением; уточнения накапливаются за несколько раундов; отмена не сохраняет; устаревшая кнопка (3 действия) даёт алерт; ApiError 404/400/403/500 на draft и на confirm; `ConnectError`; текст в `confirming` НЕ начинает новый разбор; ввод инвайт-кода и команды не уходят как ДЗ |
| `tests/unit/test_bot_api_client.py` | Тесты `post_homework` заменены на `draft_homework`/`save_homework`: путь, форма payload'а (включая пустые уточнения и `duplicate_of_id=null` по умолчанию), проброс 403 |
| `tests/unit/test_bot_formatting.py` | + 7 тестов `format_homework_draft`: предмет/описание/срок, заглушки «предмет не определён» и «не указан», вопрос уточнения, «Похоже, это уже было» (с фолбэком на текущее описание), экранирование HTML во всех полях LLM, обрезка длинного описания |

Живая проверка (не тест): бот перезапущен через `miracle_dev_launch.py` (api.telegram.org
на этой машине доступен только через локальный прокси) — `Run polling for bot
@MiracleTracker_bot`. Затем **клиентский код бота** (`bot.api_client.draft_homework` /
`save_homework`, то есть ровно то, что зовут хендлеры) прогнан против реального бэкенда:
`draft_homework` вернул `Математика` / дедлайн 2026-10-16 / `is_duplicate=true` с
`duplicate_description`, черновик с уточнениями — тоже `Математика` с дедлайном-пятницей;
`save_homework` с `duplicate_of_id` существующего задания вернул его же с
`is_duplicate=true`; неизвестный юзер дал `ApiError 404`, участник без права публикации —
`ApiError 403`. Счётчики `homework_items`/`subjects` до и после — **23/7 без изменений**,
то есть проверка не создала ни одной строки.

Живая проверка вскрыла пробел в интерфейсе 9.2, который здесь же и закрыт: в ответе
`POST /homework/draft` **не было `duplicate_of_id`** (7 полей), хотя `HomeworkConfirmRequest`
его принимает. Из-за этого бот всегда слал `duplicate_of_id=None`, и нажатие «✅ Всё верно» на
дубликате создавало ВТОРУЮ запись вместо возврата существующей — защита от дублей, которая
была в 8.3, в этом сценарии терялась. Поле добавлено в `HomeworkDraftOut` и заполняется в
роутере из найденного кандидата (`existing.id`), бот его уже читал через
`draft.get("duplicate_of_id")`, так что правка только на стороне бэкенда.

Проверено живьём сквозным путём (черновик → подтверждение): первый черновик дал
`is_duplicate=false`, `duplicate_of_id=null`; подтверждение создало задание id=1; повторный
черновик того же текста дал `is_duplicate=true`, **`duplicate_of_id=1`** и
`duplicate_description`; подтверждение с этим id вернуло ту же запись id=1 с
`is_duplicate=true`, а счётчики `homework_items`/`subjects` остались **1/1** — вторая строка
не создалась. Тестовые данные после проверки удалены (БД снова пуста).

### Шаг 9.4 — устойчивость диалога подтверждения (бот) ✅
Две находки живой проверки 9.3, обе только в боте: кнопки предыдущего
предпросмотра срабатывали по новому черновику, и число раундов уточнения не было
ограничено ничем. Бэкенд и схема БД не тронуты, миграций нет.

| Файл | Что делает |
|---|---|
| `bot/handlers/homework.py` | `_start_draft` отправляет предпросмотр **до** записи состояния и кладёт `draft_message_id` в FSM (id нужен, чтобы отличать кнопки актуального черновика; заодно падение отправки больше не оставляет пользователя в `confirming` без предпросмотра). Новый хелпер `_is_current_draft_message(callback, data)`: сверяет `callback.message.message_id` с сохранённым, а при отсутствии id или недоступном сообщении нажатие пропускает. В `handle_homework_callback` несовпадение даёт тот же алерт «Это подтверждение устарело». + `MAX_CLARIFICATION_ROUNDS = 5` и `CLARIFICATION_LIMIT_TEXT`: на исчерпании лимита `hw:clarify` отвечает алертом, НЕ меняя состояние и не трогая черновик, — подтвердить уже разобранное по-прежнему можно. В `handle_clarification_text` добавлено пояснение, почему проверка лимита стоит на входе в состояние |
| `tests/unit/conftest.py` | `FakeSession` на `SendMessage` возвращает настоящий `Message` с собственным `message_id` (счётчик `next_message_id`) — как реальный API; id пишется и в запись `self.sent`. `feed_callback` получил параметр `message_id` (по умолчанию 1) |
| `tests/unit/test_bot_homework_handler.py` | Хелпер `_draft_message_id(session_fake)`; все нажатия `hw:*` теперь идут «по сообщению текущего предпросмотра». + 4 теста: `test_button_on_previous_draft_message_shows_alert` (по одному на confirm/clarify/cancel: старый предпросмотр даёт алерт, ничего не сохраняет и не правит, а новый черновик остаётся подтверждаемым) и `test_clarification_rounds_are_capped` (после 5 раундов шестой «Уточнить» даёт алерт, разборов не прибавляется, подтверждение работает) |

Живая проверка (не тест, ровно тот сценарий, на котором находка была сделана):
предпросмотр №1 (id=1) → «🔄 Уточнить» → текст → предпросмотр №2 (id=3); нажатие
«✅ Всё верно» на **старом** сообщении → алерт «Это подтверждение устарело,
отправьте задание заново», сохранений 0, состояние осталось `confirming`; нажатие
на новом сообщении → сохранён именно второй черновик. Раунды: после 5 уточнений
(6 разборов) следующий «🔄 Уточнить» → «Слишком много уточнений…», разборов
по-прежнему 6, черновик подтверждается.

### Шаг 10.1 — HTTP-роутер расписания (бэкенд, API) ✅
Модель `ScheduleEntry` и базовый CRUD есть с Шага 6, но по HTTP слот нельзя было
ни создать, ни удалить: расписанием не управлял никто, кроме прямых вызовов CRUD.
Теперь есть роутер `/schedule` (чтение для любого участника, правка — только владелец)
и удаление слота с проверкой группы. `models.py`, миграции и бот не тронуты.

| Файл | Что делает |
|---|---|
| `backend/app/crud.py` | + `delete_schedule_entry(session, group_id, entry_id) -> bool`: слот ищется вместе с `group_id` (чужой слот не удаляется даже при известном id), `session.delete` + `flush()`, без `commit()`. False — нет слота или он из другой группы. `list_schedule`: порядок внутри дня стал `weekday → id` (было `weekday → subject_id`), предмет подгружается через `joinedload(ScheduleEntry.subject)` — `entry.subject.name` доступен без N+1 |
| `backend/app/schemas.py` | + `ScheduleEntryCreateRequest` (`telegram_user_id`, `weekday: int = Field(ge=0, le=6)` → вне диапазона 422, `subject: str`), `ScheduleEntryDeleteRequest` (`telegram_user_id`, `entry_id`), `ScheduleEntryOut` (`id`, `weekday`, `subject` строкой, как в `HomeworkOut`) |
| `backend/app/routers/schedule.py` | Новый роутер `prefix="/schedule"`. `GET /schedule?telegram_user_id=` — любому участнику группы, 404 без юзера/группы; `POST /schedule` — только владельцу (404/403), предмет через `get_or_create_subject` (нормализация 9.1), имя из пробелов → 400, запись через `upsert_schedule_entry` (повтор `weekday` + `subject` идемпотентен); `POST /schedule/delete` → `{"deleted": true}`, 404 если `delete_schedule_entry` вернул False (нет слота или чужая группа). Локальные хелперы `_resolve_member` / `_require_owner` / `_to_schedule_out` |
| `backend/app/main.py` | + `include_router(schedule.router)` |
| `tests/unit/test_crud.py` | Тест порядка переписан под `weekday → id` и доступность `entry.subject.name` (внутри дня «Физика» добавлена раньше «Математики» — порядок по id, а не по id предмета). + 2 теста `delete_schedule_entry`: удаление своего слота (True, пропадает из `list_schedule`, таблица пуста); несуществующий id и слот чужой группы → False, чужой слот остаётся |
| `tests/integration/test_schedule_api.py` | Новый, 10 тестов: владелец добавляет слоты и читает их по `weekday` (в ответе ровно `id`/`weekday`/`subject`, без `subject_id`); повтор того же `(weekday, subject)` идемпотентен; «  математика  » и «МАТЕМАТИКА» дают существующую «Математика» без дублей; предмет из пробелов → 400 и в расписании ничего не появляется; `weekday` −1 и 7 → 422; участник читает (200), но получает 403 на `POST /schedule` и `POST /schedule/delete`, слот при этом не меняется; владелец удаляет слот (200 `{"deleted": true}`), повтор → 404; владелец группы А не удаляет слот группы Б (404, чужой слот на месте); юзер без группы и неизвестный юзер → 404 на всех трёх эндпоинтах |

Живой чек на Postgres (не тест, реальный HTTP через запущенный uvicorn): `alembic check` →
«No new upgrade operations detected», `alembic current` → `fb9e1642b2b9 (head)`. Все
25 проверок прошли: пустое расписание → `[]`; повтор с «  математика  » вернул тот же `id` с
предметом «Математика»; порядок `[0, 3]`; участник читает (200), но 403 на обе правки;
предмет из пробелов → 400; `weekday` −1/7 → 422; удаление → `{"deleted": true}`, повтор → 404;
чужой слот → 404 и остаётся на месте; юзер без группы и неизвестный юзер → 404 на всех трёх.
После проверки БД очищена `TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0,
`alembic_version` не тронут.

### Шаг 10.2 — срок ДЗ по расписанию в черновике (бэкенд) ✅
Если пользователь не назвал срок («математика номер 10»), модель возвращает
`deadline=null`, и задание попадало в список без даты — даже когда предмет стоит
в расписании группы. Теперь черновик подставляет дату ближайшего занятия **кодом,
а не через LLM**, и честно помечает это флагом. Бот, `models.py` и миграции не тронуты.

| Файл | Что делает |
|---|---|
| `backend/app/crud.py` | + `get_next_lesson_date(session, group_id, subject_id, after_date=None) -> date \| None`: берёт `weekday` всех слотов группы по этому предмету; слотов нет → `None`; иначе перебирает `after_date + timedelta(days=d)` для `d` в 1..7 и возвращает первое попадание. `after_date=None` → `date.today()`. День `d=0` не рассматривается вообще: единственный слот в тот же день недели даёт ровно +7 дней |
| `backend/app/schemas.py` | `HomeworkDraftOut` + `deadline_from_schedule: bool = False` — срок подставлен по расписанию, а не взят из сообщения |
| `backend/app/routers/homework.py` | В `POST /homework/draft`: `deadline = parsed.deadline`; если он `None` **и** предмет найден в группе (`find_subject_by_name` вернул `Subject`) — `crud.get_next_lesson_date(session, group.id, subject.id)`, при непустом результате `deadline` подставляется и `deadline_from_schedule=True`. Явный срок парсера всегда приоритетнее. Предмета нет в расписании / предмет новый (ещё не в БД) → `deadline=None`, флаг `False`. Запись в БД по-прежнему отсутствует |
| `tests/unit/test_crud.py` | + 6 тестов `get_next_lesson_date` на фиксированном `after_date` (2026-10-12 = понедельник): слот через несколько дней в той же неделе; из нескольких слотов выбирается ближайший (порядок вставки не влияет); переход через воскресенье на следующую неделю; единственный слот совпадает с днём недели `after_date` → +7 дней (не сегодня); нет слотов по предмету / слоты только у другого предмета / слот в чужой группе → `None`; `after_date=None` берёт сегодня (проверка от `date.today() + 1 день`) |
| `tests/integration/test_homework_api.py` | + 4 теста: слот на `(today + 2).weekday()`, парсер вернул `deadline=None` → `deadline` = today + 2, флаг `True`; слот есть, но парсер вернул явный срок → явный срок и флаг `False`; у предмета нет слотов → `deadline=None`, флаг `False`; черновик с автодедлайном не пишет в БД (счётчики `homework_items`/`subjects` до и после — `(0, 1)`) |

Живой чек на Postgres (не тест, реальный HTTP через uvicorn и реальный Gemini):
группа создана, в расписание добавлена «Математика» на `weekday=1` (вторник),
`today=2026-11-14` (суббота). `POST /homework/draft` «математика номер 10» →
`deadline=2026-11-17` (ближайший вторник), **`deadline_from_schedule=true`**;
«математика номер 10 к завтра» → `deadline=2026-11-15`, `deadline_from_schedule=false`
(явный срок пользователя не перебивается расписанием). `GET /homework` после обоих
черновиков — `[]`, то есть автоделайн ничего не записал. После проверки БД очищена
`TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0, `alembic current` →
`fb9e1642b2b9 (head)`, `alembic check` чист.

### Шаг 10.3 — расписание в боте и пометка «(по расписанию)» ✅
Бэкенд умел хранить расписание (10.1) и подставлять по нему срок (10.2), но в
чате нельзя было ни посмотреть расписание, ни настроить его, а предпросмотр
черновика показывал автоделайн обычной датой. Теперь `/schedule` показывает
слоты по дням недели любому участнику, владелец удаляет их кнопками и
добавляет новые через выбор дня и ввод названия текстом. Бэкенд, `models.py`
и миграции не тронуты.

| Файл | Что делает |
|---|---|
| `bot/api_client.py` | + `list_schedule(telegram_user_id)` (`GET /schedule`, 404 → `None`), `add_schedule_entry(telegram_user_id, weekday, subject)` (`POST /schedule`, 400/403/404 → `ApiError`), `delete_schedule_entry(telegram_user_id, entry_id)` (`POST /schedule/delete`, 403/404 → `ApiError`) |
| `bot/formatting.py` | + `WEEKDAY_NAMES`/`WEEKDAY_SHORT_NAMES` (0 = понедельник … 6 = воскресенье, как `weekday` бэкенда), `SCHEDULE_EMPTY_TEXT`, `SCHEDULE_SUBJECT_BUTTON_LIMIT = 25`. + `format_schedule(entries, is_owner, limit=30)`: группировка по дню недели (порядок 0..6, внутри дня — порядок прихода), заголовок дня жирным, предметы строками «• …» через `html.escape`; пусто → «Расписание пока не заполнено.»; больше `limit` → «Показаны первые N из M». Участник (`is_owner=False`) получает `None` вместо клавиатуры; владельцу — кнопка «🗑 Пн: Математика» (`sched_del:<id>`, подпись БЕЗ `html.escape` по правилу 8.4в, предмет до 25 символов + «…») на каждый показанный слот и нижняя «➕ Добавить предмет» (`sched_add:start`) — всегда, даже при пустом расписании. `format_homework_draft`: при `deadline_from_schedule=true` срок печатается как «Срок: дд.мм (по расписанию)» |
| `bot/states.py` | + `ScheduleStates.waiting_for_subject`: день недели уже выбран и лежит в данных состояния, ждём название предмета текстом |
| `bot/keyboards.py` | + `schedule_weekday_keyboard()` («Пн»..«Вс» с `sched_day:0`..`sched_day:6`, ряды 4+3 и отдельная кнопка «❌ Отмена» / `sched_add:cancel`) и `schedule_cancel_keyboard()` (только «❌ Отмена»). Короткие названия дней импортируются из `bot.formatting` — нумерация дней не дублируется |
| `bot/handlers/schedule.py` | Новый роутер. `/schedule`: `state.clear()` (команда всегда начинает заново) → `get_my_group` (`None` → «Вы ещё не в группе.» + `onboarding_keyboard()`) → `list_schedule` → `format_schedule(..., is_owner=group["is_owner"])`, `parse_mode="HTML"`. Callback `sched_del:<id>`: `delete_schedule_entry` → повторный `list_schedule` → `edit_text` вида владельца + `answer("Удалено")`; «message is not modified» глотается, 403 → алерт «Только для владельца», 404 → «Запись не найдена», остальное — алерт с общим текстом. `sched_add:start`: `get_my_group` (нет группы → алерт, не владелец → алерт «Только для владельца») → правка сообщения на «Выберите день недели:». `sched_day:<0..6>`: `weekday` в FSM data + `waiting_for_subject` → «День: Среда. Напишите название предмета:». Текст в этом состоянии (свой фильтр «не команда»): `add_schedule_entry` → `state.clear()` → обновлённое расписание с «Предмет добавлен в расписание.»; 400 → просит название заново, НЕ сбрасывая состояние; 403 → сбрасывает состояние и пишет, что доступно только владельцу. `sched_add:cancel`: `state.clear()` + «Добавление отменено.» с `empty_keyboard()` |
| `bot/main.py` | `include_router(schedule_handlers.router)` ПЕРЕД `homework_handlers.router` (у приёма ДЗ broad-хендлер свободного текста) + `/schedule` «Расписание» в `BOT_COMMANDS` (пятая команда) |
| `tests/unit/test_bot_api_client.py` | + 3 теста: `list_schedule` (404 → `None`, 200 → список, путь и params), `add_schedule_entry` (payload и проброс 403), `delete_schedule_entry` (payload и 404) |
| `tests/unit/test_bot_formatting.py` | + 3 теста черновика (`deadline_from_schedule=true` → «17.11 (по расписанию)», `false` → обычный срок, флаг без даты → «не указан») и + 8 тестов `format_schedule`: группировка по дням, пустое расписание у участника (без клавиатуры) и у владельца (кнопка добавления остаётся), кнопки удаления и добавления, экранирование только в тексте, обрезка длинного предмета только в подписи кнопки, лимит и счётчик, неизвестный `weekday` не роняет форматтер |
| `tests/unit/test_bot_schedule_handler.py` | Новый, 14 тестов: `/schedule` без группы (онбординг, расписание не запрашивается), у участника (HTML без клавиатуры), у владельца (кнопки удаления и добавления), `ConnectError`; удаление слота (перерисовка + `answer("Удалено")`; 403 и 404 → алерты, сообщение не правится); полный цикл добавления (`sched_add:start` → `sched_day:2` → текст «  Химия  » → `add_schedule_entry(1001, 2, "Химия")`, сброс FSM, «Предмет добавлен в расписание.»); отмена (`sched_add:cancel` → пустая клавиатура и сброс состояния); не-владелец на `sched_add:start` → алерт; текст в `waiting_for_subject` не уходит в `draft_homework`; пробелы и 400 от бэкенда сохраняют состояние; 403 сбрасывает состояние |
| `tests/unit/test_bot_main.py` | Меню команд: 5 команд, `/schedule` «Расписание» |

Живая проверка (не тест): бэкенд поднят через uvicorn (`GET /health` → `{"status":"ok"}`,
`alembic current` → `fb9e1642b2b9 (head)`, `alembic check` → «No new upgrade operations
detected»), затем против него прогнан **клиентский код бота** (`bot.api_client` +
`bot.formatting` — ровно то, что зовут хендлеры), 25 проверок:
`add_schedule_entry(1, "Математика")` → `{id: 1, weekday: 1}`; `add(3, "  математика  ")` →
тот же предмет, `{id: 2, weekday: 3}` (нормализация 9.1 через HTTP); `add(5, "Физика")` →
`{id: 3}`. `list_schedule` → три слота, `format_schedule(is_owner=True)` дал текст
«Вторник / Четверг / Суббота» с предметами и кнопками
`('🗑 Вт: Математика','sched_del:1')`, `('🗑 Чт: Математика','sched_del:2')`,
`('🗑 Сб: Физика','sched_del:3')`, `('➕ Добавить предмет','sched_add:start')`; у участника
клавиатура — `None`. `draft_homework("математика номер 10")` → `deadline=2026-11-17`,
**`deadline_from_schedule=true`**, рендер черновика: «Срок: 17.11 (по расписанию)»;
`draft_homework("математика номер 10 к завтра")` → `2026-11-15`, `deadline_from_schedule=false`,
рендер «Срок: 15.11» (явный срок пользователя приоритетнее). Участник читает расписание (200),
но `add`/`delete` → `ApiError 403`; владелец удалил слот → `{"deleted": true}`, повтор → 404;
`add(..., "   ")` → 400. `GET /homework` после обоих черновиков — `[]`: автоделайн ничего не
записал. После проверки БД очищена `TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0,
`alembic_version` не тронут. Бот перезапущен (`Starting Miracle bot as @MiracleTracker_bot`,
`Backend is reachable`, `Run polling for bot @MiracleTracker_bot`); на этой машине
`api.telegram.org` доступен только через системный прокси `127.0.0.1:10809`, поэтому запуск
идёт через внешний `C:\Users\Aleks\miracle_dev_launch.py` — он подменяет фабрику `Bot` на
`AiohttpSession(proxy=...)`; для этого в локальный venv доустановлен `aiohttp-socks`
(в `requirements.txt` его нет: самому проекту прокси не нужен).

### Шаг 11.1 — фильтр актуальных/архивных ДЗ и поиск по заданиям (бэкенд, API) ✅
`GET /homework` отдавал все задания группы за всё время (закрытый техдолг по
фильтру дат), а поиска по заданиям не было вообще. Теперь список по умолчанию
без архива (просрочка больше 7 дней скрыта), архив запрашивается явно, и есть
`GET /homework/search` по предмету и описанию — с учётом словоформ и опечаток.
`models.py`, миграции и бот не тронуты; схема БД не менялась.

| Файл | Что делает |
|---|---|
| `backend/app/crud.py` | Константы `ARCHIVED_GRACE_DAYS = 7`, `SEARCH_LIMIT = 20`, `FUZZY_MIN_SIMILARITY = 0.25`, `MIN_STEM_LENGTH = 5`, `STEM_PREFIX_LENGTH = 4`, `_WORD_RE = [0-9a-zа-я]+`. `list_homework(session, group_id, include_archived=False, today=None)`: `include_archived=False` → `deadline IS NULL OR deadline >= (today or date.today()) - 7 дней`; `True` → все задания группы; прежняя сортировка (`subject.name NULLS LAST` → `deadline NULLS LAST` → `created_at`) сохранена. + `search_homework(session, group_id, query, limit=20)` и его приватные хелперы: `_normalize_search_text` (lower + «ё»→«е»), `_search_words`, `_shares_stem`, `_word_tier` (3 — точное слово, 2 — подстрока, 1 — общая основа, 0 — нет), `_trigrams`/`_jaccard`/`_fuzzy_similarity`, `_relevance_score` |
| `backend/app/routers/homework.py` | `GET /homework` + query-параметр `include_archived: bool = False`, проброшен в CRUD. + `GET /homework/search?telegram_user_id=&q=`: пустой `q`/из пробелов → 400, резолвинг юзера/группы как у `GET /homework` (404), ответ `list[HomeworkOut]` (поэтому `completed_by` заполняется как везде — через `_to_homework_out`). Статический `/search` объявлен перед `/{homework_id}/...` |
| `tests/unit/test_crud.py` | Тест сортировки переведён на `include_archived=True` (там фиксированные даты и проверяется только порядок). + 10 тестов: фильтр 7 дней на фиксированном `today` (сегодня-7 и без срока видны, сегодня-8 скрыт) и `include_archived=True` возвращает всё; поиск по слову из описания и по названию предмета; другая падежная форма («сочинение» → «сочинения»); опечатка по триграммам («праграф 12» и чисто триграммный «праграф»); архивное задание находится; чужая группа не попадает; порядок «релевантность → свежесть»; `limit`; пустой/пробельный запрос → `[]`; «ё» → «е» |
| `tests/integration/test_homework_api.py` | Срок в `PARSED` стал относительным (`date.today() + 30 дней`) — иначе захардкоженная дата со временем уехала бы в архив и «обычные» тесты списка падали бы от календаря. + 6 тестов: дефолтный `GET /homework` скрывает просрочку от 8 дней и показывает ровно на границе 7 дней, `include_archived=true` возвращает все три; `/homework/search` находит архивное по точному слову/фразе, по падежной форме и по опечатке; поиск отдаёт корректный `completed_by`; 400 на пустой `q` (в т.ч. из пробелов); 404 для юзера без группы и для неизвестного юзера |

**Как считается релевантность.** Область поиска — `"{subject.name or ''} {description}"`,
нормализованный текст (нижний регистр, «ё» → «е») режется на слова. Для каждого
слова запроса берётся лучшее совпадение со словами задания: точное (3), подстрока
в любую сторону (2), общая основа (1) — одинаковый префикс 4 символа у слов от
5 символов, поэтому «сочинение» находит «сочинения», а «математика» — «математике».
Оценка = доля найденных слов + 0.5 × средняя точность совпадений + 1.0 за фразу
целиком (оценки > 0 только у подходящих заданий). Триграммы (Жаккар) включаются
только если НИ ОДНО слово не совпало, поэтому опечатки не обгоняют точные
попадания: «праграф» → «параграф» даёт 4 общие триграммы из 7 (≈0.57 при пороге
0.25). При равных очках первыми идут более свежие (`created_at`, затем `id`).

Живой чек на Postgres (не тест, реальный HTTP через uvicorn на отдельном порту
8017 и реальные роутеры): группа → 3 задания (актуальное «Конспект по теме 5»
срок +5 дней, архивное «Параграф 12 упр 4» срок −30 дней, «Сочинение по роману»
без срока). `GET /homework` → **2 задания** (архивное скрыто),
`GET /homework?include_archived=true` → **3** (порядок: «История» → «Литература»,
внутри предмета по сроку). `GET /homework/search`: `параграф` → архивное задание,
`ЛИТЕРАТУРА` → сочинение (регистр не важен), `сочинение` → сочинение (падежная
форма), `праграф 12` → «Параграф 12 упр 4» (опечатка), `параграф 12` → оно же
первым (фраза целиком). `q="   "` → **400**, неизвестный юзер и юзер без группы →
**404**. После проверки `TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0,
`alembic current` → `fb9e1642b2b9 (head)`, `alembic check` → «No new upgrade
operations detected».

### Шаг 11.2 — пометка просроченных, архив в `/list` и `/search` (бот) ✅
Бэкенд 11.1 умел отдавать архив и искать по заданиям, но бот ничего из этого
не использовал: `/list` звал `GET /homework` без флагов, просроченные задания
выглядели как обычные, а поиска из чата не было вовсе. Теперь `/list` помечает
просроченное и открывает архив кнопкой внизу, а `/search` ищет с аргументом
сразу или спрашивает запрос текстом. Бэкенд, `models.py` и миграции не тронуты;
схема БД не менялась.

| Файл | Что делает |
|---|---|
| `bot/api_client.py` | `list_homework(telegram_user_id, include_archived=False)` — флаг уходит в query **всегда явно** (`False`/`True`), чтобы запрос не зависел от значения по умолчанию на другой стороне. + `search_homework(telegram_user_id, query)` → `GET /homework/search` с `params={"telegram_user_id": <id>, "q": <строка>}`; 404 → `None`, 400 (пустой запрос) и прочие не-2xx → `ApiError` |
| `bot/formatting.py` | `_deadline_as_date`: разбор ISO-строки/`date`/`datetime` в `date` — общая точка для показа срока и сравнения с сегодня; `format_deadline` переведён на неё (поведение прежнее). `format_homework_list(..., today=None, include_archived=False, show_archive_toggle=False)`: невыполненному заданию с `deadline < (today or date.today())` после « до дд.мм» дописывается « ⚠️ (просрочено)», выполненному — только « ✅» (два маркера на строку не ставятся). `_archive_toggle_row` + нижняя кнопка «📦 Показать архив» (`list:archive:1`) / «📋 Только актуальные» (`list:archive:0`); при `show_archive_toggle=True` кнопка остаётся даже на пустом списке, а текст пустого списка актуальных — «Актуальных заданий нет.» (иначе архив было бы не открыть из группы, где все задания старше 7 дней). При `show_archive_toggle=False` поведение прежнее: пустой список → `EMPTY_LIST_TEXT` и `None` вместо клавиатуры. + `format_search_results(items, telegram_user_id, query, limit=20, today=None)`: пусто → «По запросу «…» ничего не найдено.» без клавиатуры; иначе заголовок «🔍 Найдено по запросу «…»:» + тело из `format_homework_list` (те же кнопки отметки), без переключателя архива |
| `bot/states.py` | + `SearchStates.waiting_for_query` — `/search` без аргументов ждёт запрос текстом |
| `bot/keyboards.py` | + `search_cancel_keyboard()`: единственная кнопка «❌ Отмена» (`search:cancel`) |
| `bot/handlers/homework.py` | `/list` → `_send_homework_list(include_archived=False)` + кнопка архива. Callback `list:archive:<0|1>`: `list_homework(user_id, include_archived=bool(flag))` → `edit_text` с перерисованным списком (флаг активного фильтра приходит из `callback_data`, состояние в FSM не хранится); `None` (вышел из группы, пока сообщение висело) → онбординг отдельным сообщением. + `/search` (`CommandObject.args`): с аргументом — `state.clear()` и сразу результаты; без аргумента — `get_my_group` (нет группы → онбординг), `SearchStates.waiting_for_query` и приглашение с `search_cancel_keyboard()`. Текст в этом состоянии (`_is_not_command`) → `state.clear()` → `search_homework` → `format_search_results`; 400 → «Введите непустой запрос…», а не «сервис недоступен». Пустой ввод (одни пробелы) ожидание не сбрасывает. Callback `search:cancel` → `state.clear()` + «Поиск отменён.» с `empty_keyboard()` |
| `bot/main.py` | `/search` («Поиск заданий») в `BOT_COMMANDS` — теперь 6 команд в меню |
| `tests/unit/test_bot_api_client.py` | + 3 теста: `list_homework` передаёт `include_archived` явно для `False` и `True`; `search_homework` — путь `/homework/search`, params `q`, 404 → `None`, 200 → список; 400 → `ApiError` |
| `tests/unit/test_bot_formatting.py` | + 14 тестов: просрочка у невыполненного, только «✅» у выполненного, срок сегодня/в будущем не просрочен, задание без срока не бывает просроченным, мусор в `deadline` не роняет форматтер; кнопка «📦 Показать архив» / «📋 Только актуальные» и её `callback_data`, пустой список актуальных с кнопкой («Актуальных заданий нет.»), пустой архив, пустой список без переключателя (старое поведение); `format_search_results` на пустом и непустом списке, экранирование query в заголовке и в «ничего не найдено», лимит и счётчик |
| `tests/unit/test_bot_homework_handler.py` | + 10 тестов: `/list` запрашивает актуальные и показывает кнопку архива; `list:archive:1` грузит архив и меняет кнопку на `list:archive:0`; тот же колбэк без группы → онбординг и без правки сообщения; `/search запрос` ищет сразу и не включает FSM; `/search` без аргумента → приглашение + состояние, следующий текст ищет и **не создаёт черновик ДЗ**; `/search` без группы (без аргумента и с аргументом) → онбординг, поиск не вызывается; «ничего не найдено»; 400 → просьба ввести запрос; `search:cancel` чистит состояние и правит сообщение |
| `tests/unit/test_bot_main.py` | Меню команд: 6 команд, `/search` «Поиск заданий» |

**Почему просрочка считается в форматтере, а не берётся с бэкенда.** `HomeworkOut`
не отдаёт признак «просрочено», и заводить его ради подписи в чате незачем:
форматтер уже получает `deadline` и `completed_by`, а правило «срок в прошлом и
ты его не сдал» — чистая функция от этих двух полей. Отсчёт («сегодня»)
инъектируется параметром `today`, иначе тест на границу зависел бы от календаря
(та же причина, что у `crud.list_homework` в 11.1). Пометка ставится только
невыполненному заданию: «⚠️» и «✅» одновременно — противоречивый сигнал.

**Почему архив открывается кнопкой, а не вторым списком в том же сообщении.**
Активных и архивных заданий бывает много, и склейка легко перевалит за лимит
Telegram в 4096 символов. Переключатель из одной кнопки внизу даёт ровно один
экран за раз, а активный фильтр кодируется в `callback_data`
(`list:archive:<0|1>`), поэтому состояние не нужно ни хранить в FSM, ни
восстанавливать после перезапуска бота.

**Почему `/search` без аргументов идёт через FSM.** `/search параграф 12` в
Telegram неудобно набирать (пробелы в аргументах легко теряются), а свободный
текст вне FSM — это новое ДЗ. Поэтому `/search` без аргументов проверяет
группу, ставит `SearchStates.waiting_for_query` и просит запрос; текст в этом
состоянии перехватывается хендлером поиска и в разбор ДЗ не попадает — на это
есть отдельный тест. Проверка группы стоит ДО перехода в состояние: иначе
пользователь без группы ввёл бы запрос и получил 404 вместо онбординга.

Живая проверка (не тест): через **клиентский код бота** (`bot.api_client`) и
форматтеры против реального бэкенда на Postgres создана группа и два задания —
«Конспект по теме 5» срок вчера и «Параграф 12 упр 4» срок 20 дней назад.
`list_homework(include_archived=False)` вернул **только вчерашнее**, рендер
`/list` дал «1. Конспект по теме 5 до 14.11 ⚠️ (просрочено)» и кнопки
`('✅ 1. Конспект по теме 5','toggle:1')`, `('📦 Показать архив','list:archive:1')`;
`include_archived=True` вернул **оба** задания, рендер архива — «Параграф 12
упр 4 до 26.10 ⚠️ (просрочено)» и «Конспект по теме 5 до 14.11 ⚠️ (просрочено)»
с кнопкой `('📋 Только актуальные','list:archive:0')`. `search_homework("праграф
12")` (опечатка) нашёл архивное задание, `format_search_results` отрисовал
заголовок «🔍 Найдено по запросу «праграф 12»:» и одну строку; «зебра» дала
«По запросу «зебра» ничего не найдено.» без клавиатуры; неизвестный юзер дал
`None` и на списке, и на поиске, а запрос из одних пробелов — `ApiError 400`.
После проверки БД очищена `TRUNCATE ... RESTART IDENTITY CASCADE` (все 7
счётчиков 0, `alembic current` → `fb9e1642b2b9`); бот перезапущен через
`miracle_dev_launch.py` — `Backend is reachable`, `Run polling for bot
@MiracleTracker_bot`.

### Шаг 12.1 — вложения к домашним заданиям (бэкенд, API) ✅
Модель `Attachment` есть с Шага 2, но сохранить файлы при создании задания было
нельзя, и ни один ответ их не отдавал. Теперь подтверждение принимает фото и
документы, все ответы с заданиями несут список вложений, а появился
`GET /homework/{homework_id}` — одно задание со вложениями (его будет звать бот в 12.2).
Бэкенд хранит только Telegram `file_id`: сами файлы остаются в Telegram.
`models.py`, миграции и бот не тронуты — таблица `attachments` создана ещё первой
миграцией, новых полей не понадобилось.

| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | + `AttachmentFileType = Literal["photo", "document"]`, `ALLOWED_ATTACHMENT_TYPES = set(get_args(AttachmentFileType))` (набор выводится из Literal, чтобы схема и константа не разъехались), `MAX_ATTACHMENTS_PER_HOMEWORK = 5`. `AttachmentCreate`: `telegram_file_id: str` со `strip` и отказом на пустое значение, `file_type: AttachmentFileType`. `AttachmentOut`: `id`, `telegram_file_id`, `file_type: str`. `HomeworkConfirmRequest` + `attachments: list[AttachmentCreate] = []` с `Field(max_length=5)` → 6 вложений дают 422 до входа в эндпоинт. `HomeworkOut` + `attachments: list[AttachmentOut] = []` — по умолчанию пусто, старый контракт цел |
| `backend/app/crud.py` | `create_homework(..., attachments: list[dict] \| None = None)`: после `flush()` задания создаёт `Attachment` в порядке передачи и делает второй `flush()` (вложениям нужен `homework_item_id`, заданию — id до них). + `get_homework_by_id(session, group_id, homework_id)`: `WHERE id = ... AND group_id = ...`, чужое задание неотличимо от несуществующего (`None`); предмет и вложения грузятся `joinedload`/`selectinload`. `list_homework` и `search_homework` получили `selectinload(HomeworkItem.attachments)` — коллекция больше не грузится по запросу на строку |
| `backend/app/routers/homework.py` | `_to_attachment_out(attachments)` — `AttachmentOut` в порядке `id` (сортировка в Python: `order_by()` у `selectinload`/`joinedload` в SQLAlchemy 2.1 отсутствует, проверено на живом запросе). `_to_homework_out` заполняет `attachments`. `POST /homework` передаёт `payload.attachments` в `crud.create_homework`; при `duplicate_of_id` возвращается существующее задание с ЕГО вложениями, новые не дописываются. + `GET /homework/{homework_id}?telegram_user_id=`: резолвинг как у списка (404 без юзера / без группы), 404 на чужое и несуществующее задание. Комментарий про порядок роутов обновлён: `/search` объявлен ВЫШЕ `/{homework_id}`, иначе `/homework/search` попал бы в динамический роут и вернул 422 |
| `tests/unit/test_crud.py` | + 3 теста: `create_homework` без вложений (список пуст, в таблице `attachments` 0); с photo + document (привязаны к заданию, порядок по `id` совпадает с порядком передачи, читаются тем же порядком через `get_homework_by_id`); `get_homework_by_id` находит своё задание и даёт `None` на чужую группу и на несуществующий id |
| `tests/unit/test_schemas.py` | Новый, 7 тестов: константы (`{"photo", "document"}`, лимит 5); `strip` у `file_id`; пустой и «из одних пробелов» `file_id` → `ValidationError`; `"audio"` → `ValidationError`; 6 вложений в `HomeworkConfirmRequest` → `ValidationError`, ровно 5 проходят; отсутствие поля даёт `[]` |
| `tests/integration/test_homework_api.py` | + 8 тестов: confirm с photo + document отдаёт вложения в ответе, в `GET /homework`, в `GET /homework/search` и в `GET /homework/{id}` (пары `file_id`/`type` и `id` по возрастанию); без поля `attachments` — 200 и `[]`; ровно 5 вложений принимаются; 6 вложений / пустой `file_id` / `"audio"` → 422 без задания и без вложений в БД; confirm дубликата возвращает его же вложения и не дописывает новые; `GET /homework/{id}` — 200 участнику своей группы (даже без права публикации), 404 на задание чужой группы, юзера без группы, неизвестного юзера и несуществующий id. Тело confirm собрано хелпером `_confirm_body(**overrides)`, чтобы отказы проверялись тем же payload'ом |

**Почему не понадобилась миграция.** `attachments` (`homework_item_id`, `telegram_file_id`,
`file_type`, `created_at`) описана в `models.py` с Шага 2 и уже была в первой миграции:
шаг 12.1 её только заполняет. `alembic check` на Postgres перед живым чеком — «No new
upgrade operations detected», `alembic current` → `fb9e1642b2b9 (head)`.

**Почему порядок вложений задаёт сериализатор, а не запрос.** `Load.order_by()` у
`selectinload`/`joinedload` в SQLAlchemy 2.1 отсутствует (`AttributeError: 'Load' object
has no attribute 'order_by'`), а `order_by` в самом `relationship` потребовал бы правки
`models.py`, которую шаг запрещает. Поэтому коллекция грузится `selectinload` (один запрос
на выборку, без N+1), а сортировку по `id` делает `_to_attachment_out` — одно правило
для confirm, списка, поиска и `GET /homework/{id}`.

Живой чек на Postgres (не тест, реальный HTTP через uvicorn на порту 8018). **22 проверки**:
confirm с photo + document вернул вложения `[('AgAC…photo', 'photo'), ('BQAC…document',
'document')]` с id `[1, 2]`; те же вложения пришли в `GET /homework`, в
`GET /homework/search?q=стр 10` и в `GET /homework/1` — владельцу и участнику группы
(участник без права публикации читает, как и раньше); 6 вложений, пустой `file_id` и тип
`audio` → **422**, счётчики до/после совпали; задание второй группы по своему id → **404**;
юзер без группы и неизвестный юзер → **404**; несуществующее задание → **404**;
подтверждение дубликата вернуло ту же запись с прежними двумя вложениями (вложений
по-прежнему 2); запрос без поля `attachments` → 200 и `[]`. После проверки
`TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0 (включая `attachments`),
`alembic_version` не тронут; временный uvicorn остановлен.

### Шаг 12.2 — вложения в боте: приём, счётчик в черновике, отправка по кнопке ✅
Бэкенд 12.1 принимал `attachments` и отдавал их во всех ответах, но бот отвечал на
любое фото/файл заглушкой «Пока принимаю только текст»: приложить файл к заданию
из чата было нельзя, а сохранённые вложения никто не отправлял. Теперь фото и
документы прикладываются к черновику (файл с подписью сразу создаёт черновик),
предпросмотр показывает счётчик файлов, а в `/list` и `/search` у задания с
вложениями появились метка «📎N» и кнопка «📎 Файлы (N)». Бэкенд, `models.py` и
миграции не тронуты — схема БД не менялась.

| Файл | Что делает |
|---|---|
| `bot/api_client.py` | `save_homework(..., attachments: list[dict] \| None = None)` — `"attachments": attachments or []` в теле `POST /homework` (пустой список уходит явно). + `get_homework(telegram_user_id, homework_id) -> dict \| None`: `GET /homework/{homework_id}` с `params={"telegram_user_id": …}`; 404 → `None` (бэкенд не различает «нет задания» и «задание чужой группы»), остальные не-2xx → `ApiError` |
| `bot/formatting.py` | Константы `DRAFT_ATTACHMENTS_PREFIX`, `ATTACHMENT_MARK_TEMPLATE` (`" 📎{count}"`), `ATTACHMENT_BUTTON_TEMPLATE` (`"📎 Файлы ({count})"`), `ATTACHMENT_FILES_CALLBACK_PREFIX`. `format_homework_draft(draft, attachments_count=0)`: при `attachments_count > 0` дописывает «Вложения: N шт.» после срока (ноль — строки нет, предпросмотр текстового задания прежний). `format_homework_list`: у задания с непустым `attachments` в конце строки « 📎N», а в клавиатуре — вторая кнопка «📎 Файлы (N)» с `callback_data="files:<id>"` в ТОМ ЖЕ ряду, что и отметка выполнения; без вложений ряд остаётся из одной кнопки. Метки попадают и в результаты `/search` — он рисует тело через `format_homework_list` |
| `bot/handlers/homework.py` | + `MAX_ATTACHMENTS = 5` (как `schemas.MAX_ATTACHMENTS_PER_HOMEWORK`), `MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024`, тексты `ATTACHMENT_TOO_LARGE_TEXT` / `ATTACHMENTS_LIMIT_TEXT` / `ATTACHMENT_CAPTION_PROMPT_TEXT` / `UNSUPPORTED_CONTENT_TEXT` / `ATTACHMENTS_NOT_FOUND_TEXT`. + `_extract_attachment(message) -> (dict \| None, str \| None)`: фото → `message.photo[-1]`, документ → `message.document`, `file_size > 20 МБ` → ошибка. `_start_draft(..., attachments=None)` кладёт список в FSM (`attachments`) и печатает предпросмотр со счётчиком. + `_refresh_draft_preview(...)` — правит сообщение по `draft_message_id` (нет id → присылает новый предпросмотр и возвращает его id). `_confirm_draft(..., attachments)` передаёт файлы в `save_homework`. + `handle_media_with_caption` (`StateFilter(None)`): фото/документ с подписью → `_start_draft(raw_text=caption, attachments=[файл])`, без подписи (или с подписью-командой) → просьба добавить подпись. + `handle_media_for_draft` (`confirming`): файл дописывается в список, 6-й файл и файл больше 20 МБ отклоняются БЕЗ сброса черновика и состояния. `handle_unsupported_content` теперь отвечает «Принимаю только текст, фото и документы.». Callback `files:<id>`: `get_homework` → `answer_photo`/`answer_document` по `telegram_file_id`, `None` или пустой список → алерт «Вложения не найдены», прочие `ApiError` → алерт с общим текстом ошибки |
| `tests/unit/conftest.py` | `FakeSession` поддерживает `SendPhoto`/`SendDocument`: пишет их в тот же журнал `sent` (с ключами `method` и `file_id`) и возвращает настоящий `Message`; у записей `SendMessage` тоже появился `method`. + хелперы `photo_sizes(file_id, file_size)` (последним идёт самое большое превью — его и берёт хендлер) и `document_object(file_id, file_size, file_name)` |
| `tests/unit/test_bot_api_client.py` | + 5 тестов: `save_homework` передаёт вложения, по умолчанию шлёт `[]`; `get_homework` — 200 → dict, 404 → `None`, 403 → `ApiError`, путь `/homework/7` и params |
| `tests/unit/test_bot_formatting.py` | + 5 тестов: черновик без `attachments_count` не содержит строки о вложениях, с `attachments_count=2` — «Вложения: 2 шт.» после срока; «📎2» в тексте только у своего задания; кнопка «📎 Файлы (2)» с `files:<id>` стоит вторым столбцом в ряду отметки, у задания без файлов ряд из одной кнопки; счётчики не перетекают между заданиями |
| `tests/unit/test_bot_homework_handler.py` | + 12 тестов (один параметризован на два случая), ещё один тест переписан: фото с подписью создаёт черновик с 1 вложением и подтверждение отправляет его в `save_homework`; документ с подписью тоже; файл переживает раунд уточнения; в `confirming` фото и документ добавляются и перерисовывают предпросмотр (та же клавиатура, `hw:*` работают по исходному id); 6-й файл отклоняется, черновик цел и подтверждается с 5 файлами; фото > 20 МБ с подписью не создаёт черновик; документ > 20 МБ в `confirming` не меняет предпросмотр и не мешает подтвердить; `files:<id>` шлёт `SendPhoto`+`SendDocument` в порядке вложений; `None`/пустой список → алерт «Вложения не найдены»; `ApiError 500` → алерт «Сервис временно недоступен». Фото без подписи больше не даёт «Пока принимаю только текст», стикер — новый текст |

**Почему вложения живут в FSM, а не в черновике на бэкенде.** Черновик (9.2) по
правилу ничего не пишет в БД, а `POST /homework/draft` вложений не принимает:
`Attachment.homework_item_id` not null. Значит файл до подтверждения хранить
негде, кроме состояния бота, — там он и лежит списком `{telegram_file_id, file_type}`
и уходит на бэкенд одним пакетом в `POST /homework`.

**Почему подпись к файлу — это текст задания.** Отдельного шага «пришли текст,
потом прицепи файл» для нового задания не нужно: Telegram уже даёт подпись к
медиа. Поэтому фото с подписью сразу создаёт черновик, а файл без подписи
разбирать нечего — бот просит подпись и предлагает второй путь (отправить текст,
затем прикрепить файл к готовому черновику).

**Почему лимиты проверяет бот, а не бэкенд.** Бэкенд отклоняет 6 вложений или
неизвестный тип целиком (422, задание не создаётся) — то есть пользователь
потерял бы задание из-за лишнего файла. Бот проверяет `MAX_ATTACHMENTS` и размер
до отправки и отказывает только в файле, оставляя черновик подтверждаемым.
20 МБ — предел Bot API на скачивание файла ботом, поэтому больший файл всё равно
не отправить обратно.

**Почему у фото берётся `message.photo[-1]`.** Telegram присылает превью по
возрастанию размера, и `file_id` миниатюры ведёт на миниатюру: отправка её обратно
показала бы пользователю картинку в 90 px вместо оригинала.

**Почему `files:<id>` читает задание заново, а не берёт `file_id` из `callback_data`.**
`callback_data` ограничена 64 байтами, а `telegram_file_id` — это 60–80 символов,
так что id файлов в кнопку не помещаются (и список мог бы устареть). Один
`GET /homework/{id}` отдаёт актуальные вложения текущей группы.

Живая проверка (не тест): бэкенд поднят через uvicorn на порту 8018 (dev-сервер на
8000 не трогался), `alembic current` → `fb9e1642b2b9 (head)`, `alembic check` →
«No new upgrade operations detected». Через **клиентский код бота**
(`bot.api_client`) и форматтеры, 9 проверок: группа создана, `draft_homework`
«математика номер 5 стр 12» → `Математика` / «номер 5 стр 12», счётчики при этом
`homework_items=0`; предпросмотр без файлов строки о вложениях не содержит, с
`attachments_count=2` печатает «Вложения: 2 шт.» после срока; `save_homework` с
`photo` + `document` вернул оба вложения в порядке передачи (`id` 1 и 2),
`homework_items=1`, `attachments=2`; рендер `/list` дал строку
«1. номер 5 стр 12 📎2» и ряд
`[('✅ 1. номер 5 стр 12', 'toggle:1'), ('📎 Файлы (2)', 'files:1')]` с кнопкой
архива ниже; `get_homework` отдал те же два `file_id`, несуществующее задание —
`None`; `search_homework` вернул задание с двумя вложениями. После проверки
`TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0, `alembic_version` не
тронут. Бот перезапущен через `miracle_dev_launch.py` (`Starting Miracle bot as
@MiracleTracker_bot`, `Backend is reachable`, `Run polling for bot
@MiracleTracker_bot`).

### Шаг 13.1 — режимы расписания, чётность недель и типы недель слотов ✅
`ScheduleEntry` хранил только `(group_id, weekday, subject_id)`, а
`get_next_lesson_date` смотрел ровно 7 дней вперёд. Для вузов этого мало: пара
бывает раз в две недели («физра только по чётным»), и без чётности дедлайн
ставился бы на пропущенную неделю. Теперь у группы есть режим расписания и
якорь чётности, у слота — тип недели, а расчёт дедлайна в biweekly перебирает
14 дней. Роутеры, схемы API и бот не тронуты: новые значения по умолчанию
(`weekly` / `every`) сохраняют старый контракт, поэтому 13.2 (HTTP) и 13.3 (бот)
могут лечь сверху без ломающих правок.

| Файл | Что делает |
|---|---|
| `backend/app/models.py` | `Group`: + `schedule_mode` (`String(20)`, not null, `default`/`server_default` = `"weekly"`) и `parity_anchor` (`Date`, nullable — понедельник НЕЧЁТНОЙ недели). `ScheduleEntry`: + `week_type` (`String(10)`, not null, `default`/`server_default` = `"every"`), уникальный констрейнт расширен до `(group_id, weekday, subject_id, week_type)` и переименован в `uq_schedule_entries_group_id_weekday_subject_id_week_type` (то же правило именования, что у прежнего) |
| `backend/alembic/versions/6eced0f92b82_schedule_modes_parity_anchor_and_week_.py` | Миграция `fb9e1642b2b9 → 6eced0f92b82`: `ADD COLUMN` ×3 с `server_default` (существующие строки становятся `weekly`/`every`, данные не переносятся) + `drop_constraint`/`create_unique_constraint` под новое имя. `downgrade`: сначала схлопывает дубли через `DELETE ... WHERE id NOT IN (SELECT MIN(id) ... GROUP BY group_id, weekday, subject_id)` — без этого старый трёхколоночный констрейнт не создался бы, если в группе есть слот и на чётной, и на нечётной неделе; затем возвращает старый констрейнт и убирает колонки |
| `backend/app/crud.py` | Константы `SCHEDULE_MODE_WEEKLY/BIWEEKLY`, `ALLOWED_SCHEDULE_MODES`, `WEEK_TYPE_EVERY/ODD/EVEN`, `ALLOWED_WEEK_TYPES`, `WEEK_PARITIES`, `WEEKLY_LOOKAHEAD_DAYS = 7`, `BIWEEKLY_LOOKAHEAD_DAYS = 14`. + `get_week_parity(target_date, parity_anchor)` — чистая функция, считает понедельники и делит разницу на 7. + `set_group_schedule_mode(session, group, schedule_mode, current_week_parity=None, today=None)` — валидирует режим и чётность, при `even` ставит якорь на неделю назад, при `weekly` оставляет и слоты, и якорь. `upsert_schedule_entry` + `week_type="every"` (валидируется, ищется в составе уникального ключа), `list_schedule` сортирует `weekday → week_type → id`, `get_next_lesson_date` учитывает режим и чётность (см. решения ниже) |
| `tests/unit/test_models.py` | Обновлён тест уникальных констрейнтов (4 колонки) + новый `test_schedule_mode_and_week_type_defaults`: длина/`nullable`/дефолты (и Python, и server) новых колонок, `parity_anchor` nullable |
| `tests/unit/test_crud.py` | + 15 тестов: чётность по неделям якоря (вперёд, назад, через 2 недели), одинаковый ответ для любого дня недели и для якоря-не-понедельника; новая группа `weekly` без якоря; `biweekly` с `current_week_parity="odd"` и `"even"`; возврат в `weekly` без потери слотов и якоря; `ValueError` на неизвестный режим, неизвестную чётность и `biweekly` без якоря (группа при этом не меняется); три `week_type` в один день не конфликтуют и идемпотентны внутри своего типа; `ValueError` на неизвестный `week_type`; порядок `weekday → week_type → id`; дедлайн в biweekly для `even`-слота (через 8 дней из нечётной недели и через 14 — из чётной, где горизонт 7 не хватил бы), `every` в обе недели, `weekly` игнорирует `odd`/`even`, а `biweekly` без якоря не падает и считает как `weekly` |

**Почему `parity_anchor` всегда понедельник нечётной недели.** Одной колонкой
нужно однозначно отвечать на вопрос «какая неделя сейчас» для любой даты.
Если хранить «какую-нибудь дату чётной недели», то чётность пришлось бы
пересчитывать от флага, которого нет. Понедельник нечётной недели — самодостаточная
точка отсчёта: `weeks_diff % 2 == 0` → нечётная, и никакого второго поля не
требуется. Поэтому `current_week_parity="even"` ставит якорь на
`current_monday - 7 дней`: сегодняшняя неделя чётная, значит предыдущая —
нечётная, и она же становится якорем.

**Почему горизонт в biweekly — 14 дней, а не 7.** Полный цикл чередования
занимает две недели. Если искать только неделю вперёд, `even`-слот текущей
чётной недели не находится никогда (следующее такое занятие — через 14 дней, а
не через 7), и задание молча остаётся без дедлайна. Две недели гарантируют
находку для любого существующего слота: каждый день недели в 14-дневном окне
встречается и в чётном, и в нечётном варианте. В `weekly` горизонт остался 7 —
там второй недели в модели нет.

**Что происходит со слотами при смене режима.** Режим — свойство группы, а не
слотов: `weekly` не удаляет ни `odd`/`even`-слоты, ни `parity_anchor`, а просто
перестаёт их учитывать в расчёте дедлайна. Это осознанно: возврат в `biweekly`
не должен требовать повторного ввода чётности и заново собранного расписания,
а случайное переключение не должно стирать данные. Обратная сторона — в
`weekly` слоты `odd`/`even` «молчат»: если у предмета есть только они, дедлайн
не появится. Это закреплено тестом и вынесено в техдолг как вопрос UX для 13.3.

**Почему уникальность включает `week_type`.** «Физкультура в понедельник» может
стоять и в нечётную, и в чётную неделю: это два разных занятия, а не дубль.
Внутри одного типа недели идемпотентность сохранена, поэтому `POST /schedule`
(13.2) остался идемпотентным. Валидация значений (`weekly`/`biweekly`,
`every`/`odd`/`even`) живёт в CRUD (`ValueError`), а не в констрейнте — как у
`posting_policy` и `weekday`: правило меняется без миграции.

Живой чек на Postgres (не тест). `alembic upgrade head` с `fb9e1642b2b9` →
`6eced0f92b82`, `alembic check` — «No new upgrade operations detected»;
`downgrade -1` → `upgrade head` проходят чисто. Отдельно проверен `downgrade`
**при наличии дублей**: у одного предмета стояли `every`+`odd`+`even` в
понедельник — после отката 5 слотов превратились в 3 (по одному на
`group/weekday/subject`), старый констрейнт
`uq_schedule_entries_group_id_weekday_subject_id` вернулся, `week_type` и
колонки группы исчезли. Смоук по коду приложения (не HTTP): новая группа —
`weekly` без якоря; `set_group_schedule_mode(..., "biweekly", "odd",
today=среда)` дал якорь `2026-11-16` (понедельник) и `get_week_parity` = `odd`;
`every`-слот среды → `2026-11-18`; отдельный предмет с `even`-слотом в
понедельник → `2026-11-23` (следующая, чётная неделя), а из понедельника чётной
недели — `2026-12-07` (полный цикл, +14); переключение в `weekly` сохранило 5
слотов и якорь, но `odd`/`even` перестали давать дедлайн; порядок `list_schedule`
— `[(0,'even'), (0,'even'), (0,'every'), (0,'odd'), (2,'every')]`; в БД
`schedule_mode` = `'weekly'::character varying(20) NOT NULL`, `week_type` =
`'every'::character varying(10) NOT NULL`, `parity_anchor` nullable, и
единственный уникальный констрейнт — четырёхколоночный. После проверки
`TRUNCATE ... RESTART IDENTITY CASCADE`: все 7 счётчиков 0, `alembic_version` →
`6eced0f92b82 (head)`.

### Шаг 13.2 — `week_type` в API расписания и управление режимом группы ✅
13.1 научил БД и CRUD хранить режим группы, якорь чётности и тип недели слота,
но HTTP-слой об этом не знал: `week_type` нельзя было ни передать, ни увидеть,
а режим переключался только прямым вызовом CRUD. Теперь `POST /schedule`
принимает `week_type`, `GET /schedule` его отдаёт, `POST /schedule/mode`
переключает режим владельцем, а статус группы несёт режим и чётность идущей
недели. Бот, `models.py` и миграции не тронуты — миграций нет.

| Файл | Что делает |
|---|---|
| `backend/app/schemas.py` | + `ScheduleMode`, `WeekParity`, `WeekType` (Literal'ы `weekly`/`biweekly`, `odd`/`even`, `every`/`odd`/`even`). `ScheduleEntryCreateRequest.week_type: WeekType = "every"`, `ScheduleEntryOut.week_type: str = "every"` — дефолты держат старый контракт. + `ScheduleModeUpdateRequest` (`telegram_user_id`, `schedule_mode`, `current_week_parity: WeekParity \| None = None`) и `ScheduleModeOut` (`schedule_mode`, `current_week_parity: str \| None`). `GroupStatusOut` + `schedule_mode: str = "weekly"` и `current_week_parity: str \| None = None` |
| `backend/app/routers/groups.py` | `_to_group_status` заполняет `schedule_mode` и `current_week_parity`: `crud.get_week_parity(date.today(), group.parity_anchor)` только при `biweekly` с якорем, иначе `None`. Действует на всех трёх эндпоинтах с `GroupStatusOut` (`POST /groups`, `POST /groups/join`, `GET /groups/me`) |
| `backend/app/routers/schedule.py` | `_to_schedule_out` отдаёт `week_type`. В `POST /schedule`: если группа не в `biweekly`, а `week_type != "every"` → **400** (в еженедельном режиме такой слот молча не учитывался бы автодедлайном); `week_type` уходит в `crud.upsert_schedule_entry`. + `POST /schedule/mode`: `_resolve_member` (404) → `_require_owner` (403) → `crud.set_group_schedule_mode(..., current_week_parity=...)`; `ValueError` из CRUD → **400** с его текстом; `commit()` → `ScheduleModeOut` с чётностью на сегодня (`_current_week_parity`: `odd`/`even` для biweekly с якорем, иначе `None`) |
| `tests/integration/test_schedule_api.py` | Проверка ключей ответа обновлена (`id`/`weekday`/`subject`/`week_type`; `subject_id` по-прежнему не отдаётся) + дефолт `week_type="every"`, когда поле не передавали. + 8 тестов: переключение в `biweekly` с `odd` и `even` (ответ и `GET /groups/me`); `biweekly` впервые без чётности → 400 и режим не меняется; повтор `biweekly` при сохранённом якоре без чётности → 200; возврат в `weekly` → `current_week_parity=None`, слоты и их `week_type` на месте; смена режима только владельцем (403), 404 для юзера без группы и неизвестного (в т.ч. в «все эндпоинты» тестах); невалидный режим и невалидная чётность → 422 без изменения группы; в `biweekly` `odd` и `even` в один день для одного предмета — две записи, повтор внутри своего типа идемпотентен, порядок `weekday → week_type → id`; `odd`/`even` в `weekly` → 400 и ничего не пишется; неизвестный `week_type` → 422 |
| `tests/integration/test_homework_api.py` | + сквозной HTTP-тест 13.2: `POST /schedule/mode` (biweekly, текущая неделя `odd`) → слот `week_type="even"` в текущий день недели → `POST /homework/draft` без срока в тексте отдаёт дату следующей (чётной) недели и `deadline_from_schedule=true` |

**Почему слот `odd`/`even` в режиме `weekly` — 400, а не «сохраним, вдруг
пригодится».** В еженедельном режиме `get_next_lesson_date` смотрит только
`every` (13.1), поэтому такой слот не влиял бы на дедлайн вообще: пользователь
добавил бы «физру по чётным», не увидел срока и решил, что сломан расчёт.
Отказ на входе переносит ошибку в момент, когда её видно, и не оставляет в БД
слоты, которые нельзя объяснить. Обратная сторона осознанна: переключение
`biweekly → weekly` уже существующие `odd`/`even`-слоты не трогает и не
предупреждает (решение 13.1) — это открытый UX-вопрос для 13.3.

**Почему `week_type` отдаётся всегда, даже для `every`.** Развилка «поле только
когда не `every`» заставила бы клиента (бота в 13.3, Mini App потом) различать
два вида ответа и подставлять дефолт — то есть дублировать правило бэкенда.
Одно правило без ветвлений дешевле, а поле ничего не стоит.

**Почему чётность текущей недели считает бэкенд, а не бот.** Якорь — понедельник
НЕЧЁТНОЙ недели: правило простое, но реализованное неверно оно тихо даёт
дедлайны не в те недели. `GroupStatusOut.current_week_parity` и
`ScheduleModeOut.current_week_parity` считаются одним `crud.get_week_parity` на
`date.today()`, поэтому второй копии арифметики у клиентов не появляется.
Сырой `parity_anchor` наружу не отдаётся: клиенту нужен ответ «какая неделя
сейчас», а не точка отсчёта.

**Почему `POST /schedule/mode`, а не `PATCH /groups/{id}`.** По образцу
`POST /schedule/delete` и `POST /groups/leave`: у бота один простой метод
клиента вместо набора HTTP-глаголов, а режим расписания логично живёт рядом с
остальными операциями над расписанием. Резолвинг и проверка владельца — те же
`_resolve_member`/`_require_owner`, что у остальных эндпоинтов расписания.

Живой чек на Postgres (не тест, реальный HTTP через uvicorn на порту 8019).
`alembic current` → `6eced0f92b82 (head)`, `alembic check` → «No new upgrade
operations detected». **21 проверка**: новая группа отдаёт `weekly` без
чётности; `even`-слот в `weekly` → **400**; `POST /schedule/mode` biweekly без
чётности → **400**, режим остался `weekly`; включение с
`current_week_parity="odd"` → `{biweekly, odd}` и то же в `GET /groups/me`;
повторное включение без чётности → 200 и `odd` (якорь сохранён); в один день
(вторник) добавлены `every` («Математика») и `even` («Физика») — два разных
`id`, `GET /schedule` отдал `[(1,'even','Физика'), (1,'every','Математика')]`
с `week_type` и без `subject_id`. `POST /homework/draft` с реальным Gemini:
«математика номер 5 стр 12» → **`2026-11-17`** (`every`-слот, ближайший вторник
от 2026-11-16) и `deadline_from_schedule=true`; «физика номер 5 стр 12» →
**`2026-11-24`**, то есть следующая (чётная) неделя, тоже с флагом. Возврат в
`weekly` → `current_week_parity=None`, оба слота и их `week_type` на месте,
новый `odd`-слот → 400. Черновики не создали ни одного задания
(`GET /homework` — `[]`). После проверки `TRUNCATE ... RESTART IDENTITY
CASCADE`: все 7 счётчиков 0, `alembic_version` → `6eced0f92b82`; временный
uvicorn остановлен.

Первый прогон живой проверки упал на сетевом сбое Gemini
(`RemoteProtocolError: Server disconnected without sending a response`) — это не
код 13.2, но находка: транспортные ошибки LLM не превращаются в
`LLMUnavailableError` (ретрай ждёт только `APIError` 503/429) и дают 500.
Записано в техдолг; повторный прогон прошёл целиком.

### Шаг 13.3 — режим, чётность и типы недель в боте (`/schedule`)
Подшаг закрывает 13.1–13.2 на стороне чата: бот показывает режим группы и
чётность идущей недели, помечает мигающие пары «(чёт)»/«(нечёт)», в режиме
«две недели» спрашивает тип недели при добавлении слота, а владелец
переключает режим кнопками. Раньше `/schedule` работал с одной неделей: тип
недели не передавался и не показывался, режим менялся только прямым вызовом
CRUD. Бэкенд, `models.py` и миграции не тронуты — миграций нет.

| Файл | Что делает |
|---|---|
| `bot/api_client.py` | `add_schedule_entry(telegram_user_id, weekday, subject, week_type="every")` — `week_type` уходит в теле `POST /schedule` всегда (400 на `odd`/`even` в `weekly` пробрасывается как `ApiError`). + `set_schedule_mode(telegram_user_id, schedule_mode, current_week_parity=None)` → `POST /schedule/mode`; `current_week_parity` уходит явно, в том числе `null`; 400/403/404 — `ApiError` |
| `bot/formatting.py` | Константы режимов и типов недели (`SCHEDULE_MODE_*`, `WEEK_TYPE_*`, `PARITY_*`), шапка `SCHEDULE_BIWEEKLY_HEADER` = «📅 Режим: 2 недели», суффиксы чётности (` (сейчас нечётная)` / ` (сейчас чётная)`), пометки слотов `WEEK_TYPE_SUFFIXES` (` (нечёт)` / ` (чёт)`), `SCHEDULE_PARITY_UNUSED_HINT` и тексты кнопок режима. + `_week_type_suffix`, `has_parity_entries`, `_schedule_mode_rows`. `format_schedule(..., schedule_mode="weekly", current_week_parity=None)`: при `biweekly` шапка режима с текущей неделей; слоты `odd`/`even` получают суффикс и в тексте, и в подписи кнопки удаления, `every` (и отсутствие поля) — без суффикса; при `weekly` с оставшимися `odd`/`even`-слотами внизу текста появляется пояснение, что в сроках они не участвуют; в клавиатуре владельца под «➕ Добавить предмет» — `sched_mode:biweekly` (в `biweekly` текст «🔄 Сменить чётность недели», в `weekly` — «🔁 Режим: 2 недели (чёт/нечёт)») и в `biweekly` дополнительно `sched_mode:weekly` («🔁 Режим: 1 неделя») |
| `bot/keyboards.py` | + `schedule_parity_keyboard()` («1️⃣ Нечётная» / `sched_parity:odd`, «2️⃣ Чётная» / `sched_parity:even`, «❌ Отмена» / `sched_add:cancel`). + `schedule_week_type_keyboard()` («Каждую неделю» / `sched_wtype:every`, «Только нечётная» / `sched_wtype:odd`, «Только чётная» / `sched_wtype:even`, «❌ Отмена») |
| `bot/handlers/schedule.py` | Хелперы `_group_schedule_mode` / `_group_week_parity` (`.get` с дефолтом `weekly`/`None` — старые ответы и моки без ключей не падают), `_render_schedule(..., schedule_mode, current_week_parity)` и `_render_current_schedule(user_id, is_owner)`, который перечитывает `get_my_group` перед рендером. `/schedule` рисует вид с режимом и чётностью из статуса группы; удаление слота и показ расписания после добавления идут через `_render_current_schedule`, поэтому шапка `biweekly` не пропадает. `sched_add:start` кладёт режим группы в FSM; `sched_day:<0..6>` в `biweekly` спрашивает тип недели («День: Вторник. На какой неделе проходит предмет?» + `schedule_week_type_keyboard()`), в `weekly` сразу ставит `week_type="every"` и просит предмет; `sched_wtype:<every|odd|even>` пишет тип в FSM и просит предмет текстом («День: Вторник (чётная). Напишите название предмета:»); текст в `waiting_for_subject` передаёт `week_type` в `add_schedule_entry`. + `sched_mode:biweekly` (проверка владельца через `get_my_group` → «Какая неделя идёт сейчас?»), `sched_parity:<odd|even>` (`set_schedule_mode(..., "biweekly", parity)` → перерисовка из ответа → «Режим обновлён»; 403 → алерт «Только для владельца»), `sched_mode:weekly` (`set_schedule_mode(..., "weekly")` → перерисовка `weekly` без чётности → «Включён режим одной недели»). Кнопка «❌ Отмена» у выбора чётности и типа недели — общий `sched_add:cancel` |
| `tests/unit/test_bot_api_client.py` | + 4 теста: `add_schedule_entry` шлёт `week_type` по умолчанию (`every`); параметризованно `odd`/`even`; `set_schedule_mode` — путь `/schedule/mode`, payload с чётностью, проброс 400 и 403; `current_week_parity` уходит явным `null`, когда режим без чётности |
| `tests/unit/test_bot_formatting.py` | + 12 тестов: `weekly` без шапки; шапка `biweekly` с «сейчас нечётная» / «сейчас чётная» / без чётности; пометки `(нечёт)`/`(чёт)` в тексте; те же пометки в подписях кнопок удаления; кнопки «Сменить чётность» + «Режим: 1 неделя» у владельца в `biweekly`; «Режим: 2 недели (чёт/нечёт)» в `weekly`; участник видит шапку и пометки, но без клавиатуры; пояснение про неучаствующие в сроках пары в `weekly` со старыми `odd`/`even`-слотами (и его отсутствие без них); ответ бэкенда без `week_type` даёт ни пометок, ни пояснения. Три прежних теста обновлены под новую раскладку клавиатуры (кнопка режима ниже добавления) |
| `tests/unit/test_bot_schedule_handler.py` | + 9 тестов: включение `biweekly` (кнопка → выбор недели → `set_schedule_mode(1001, "biweekly", "odd")` → biweekly-рендер и «Режим обновлён»; до выбора чётности режим не меняется); возврат в `weekly` (пояснение, шапки нет, единственная кнопка режима); не-владелец на `sched_mode:biweekly` — алерт без правки сообщения; не-владелец на `sched_parity:*` и `sched_mode:weekly` — 403 бэкенда даёт алерт; добавление в `biweekly` через выбор типа недели (`sched_add:start` → `sched_day:1` → `sched_wtype:even` → текст → `add_schedule_entry(..., week_type="even")`, шапка режима в обновлённом списке); добавление в `weekly` идёт сразу к предмету с `week_type="every"`; `sched_wtype:*` без выбранного дня просит открыть `/schedule` заново; 400 от `set_schedule_mode` — алерт с общим текстом. Все прежние фейки `add_schedule_entry` получили параметр `week_type` |

Живая проверка (не тест): бэкенд поднят через uvicorn на порту 8020 (dev-сервер
на 8000 не трогался), `alembic current` → `6eced0f92b82 (head)`, `alembic check`
→ «No new upgrade operations detected». Через **клиентский код бота**
(`bot.api_client`) и форматтеры, **31 проверка**: новая группа — `weekly` без
чётности, в рендере нет шапки, у владельца кнопки
`['sched_add:start', 'sched_mode:biweekly']`; `set_schedule_mode(..., "biweekly")`
без чётности → **400**; включение с `odd` → `{biweekly, odd}` и то же в
`GET /groups/me`. В понедельник нечётной недели добавлены слоты на вторник:
«Математика» (`every`) и «Физика» (`even`) — рендер владельца дал
шапку «📅 Режим: 2 недели (сейчас нечётная)», строки «• Физика (чёт)» и
«• Математика» без пометки, кнопки
`['🗑 Вт: Физика (чёт)', '🗑 Вт: Математика', '➕ Добавить предмет', '🔄 Сменить чётность недели', '🔁 Режим: 1 неделя']`;
участник видит ту же шапку и пометки без клавиатуры, а `set_schedule_mode` от
его имени → **403**. `draft_homework("физика номер 5 стр 12")` → **`2026-11-24`**
(следующая чётная неделя) с `deadline_from_schedule=true`, рендер черновика
«Срок: 24.11 (по расписанию)»; «математика номер 7 стр 3» → `2026-11-17`
(ближайший вторник). Возврат в `weekly` → `{weekly, None}`: шапки нет,
пометки и слоты на месте, внизу текста пояснение
«ℹ️ Пары с пометкой (чёт)/(нечёт) не учитываются…», у владельца одна кнопка
`['sched_del:2', 'sched_del:1', 'sched_add:start', 'sched_mode:biweekly']`;
`odd`-слот в `weekly` → **400**, а `every` добавляется. Неизвестный юзер →
`list_schedule` вернул `None`. После проверки `TRUNCATE ... RESTART IDENTITY
CASCADE`: все 7 счётчиков 0, `alembic_version` → `6eced0f92b82`; временный
uvicorn остановлен, бот перезапущен через `miracle_dev_launch.py`
(`Starting Miracle bot as @MiracleTracker_bot`, `Backend is reachable`,
`Run polling for bot @MiracleTracker_bot`).

### Шаг 14.1 — распознавание расписания (текст, таблицы, фото) и устойчивость LLM ✅
Две проблемы сразу. Первая: живой чек 13.2 поймал `httpx.RemoteProtocolError` от
Gemini, и он не ретраился (декоратор ждал только `APIError` 503/429), не
оборачивался в `LLMUnavailableError`, а в `POST /homework/draft` ошибки LLM
вообще не маппились в HTTP — наружу летел необработанный 500. Вторая: 15–20
пар вводить в `/schedule` по одной кнопке неудобно, нужен разбор расписания
целиком. Теперь LLM-слой умеет читать расписание из текста, таблицы и фото, а
сетевые обрывы повторяются и превращаются в честные 503/502. Бот, `models.py` и
миграции не тронуты — миграций нет.

| Файл | Что делает |
|---|---|
| `backend/app/llm/parser.py` | `_is_transient_gemini_error` → `_is_transient_error`: к 503/429 добавляется `httpx.TransportError` (включая `RemoteProtocolError`, `ConnectError`, `ReadTimeout` — все три реально покрыты базовым классом). `_unavailable_from_exception` — единый текст `LLMUnavailableError` для ответа API и сетевого сбоя. Один общий `_generate_with_retry(client, *, contents, system_instruction, response_schema)` вместо четырёх копий (текст, дубликаты, расписание из текста, расписание из фото); `_parse_structured_response` — общий разбор structured output (`LLMParsingError` на пустой/невалидный ответ); `_call_llm_and_parse` — единственное место, где `APIError`/`TransportError` после всех попыток становятся `LLMUnavailableError`. Удалён лишний `_check_duplicate_with_retry` (двойной retry дал бы 9 попыток вместо 3). + `_build_schedule_prompt`, `SCHEDULE_IMAGE_INSTRUCTION`, `_canonical_subject`, `_normalize_parsed_schedule`, `parse_schedule_text`, `parse_schedule_image`, `extract_text_from_table` и приватные читалки CSV/XLSX (`_decode_csv`, `_detect_csv_delimiter`, `_join_table_rows`, `_xlsx_shared_strings`, `_column_index`, `_xlsx_cell_text`, `_xlsx_sheet_rows`, `_xlsx_sheet_names`, `_extract_xlsx_text`) |
| `backend/app/llm/schemas.py` | + `ParsedScheduleSlot` (`weekday: int = Field(..., ge=0, le=6)`, `subject: str`, `week_type: Literal["every", "odd", "even"] = "every"`) и `ParsedSchedule` (`slots: list[ParsedScheduleSlot] = []`) |
| `backend/app/routers/homework.py` | + `_call_llm(func, *args, **kwargs)`: `LLMUnavailableError` → **503** `LLM service is temporarily unavailable`, `LLMParsingError` → **502** `Failed to parse LLM response`. Через него идут и `parse_homework_text`, и `check_duplicate` (обе живут в `POST /homework/draft`, поэтому падение любой из них больше не даёт 500) |
| `tests/unit/test_parser.py` | + 20 тестов: 2 обрыва (RemoteProtocolError + ConnectError) → успех на 3-й попытке, 3 обрыва → `LLMUnavailableError`, то же для `check_duplicate` (`ReadTimeout`); `parse_schedule_text` — нормализованные слоты и `response_schema`, пустой/пробельный текст без вызова LLM, `weekly` форсит `every`, `biweekly` сохраняет odd/even, ключевые фразы промпта (режимы, маркеры недели, `slots=[]`), схлопывание дубликатов и отбрасывание пустых предметов, слот с `weekday` вне 0..6 (через `model_construct`), невалидный ответ → `LLMParsingError`, ретрай обрыва; `parse_schedule_image` — байты и `mime_type` уходят в `types.Part.from_bytes`, нормализация, `ValueError` без вызова LLM на `image/gif`/`application/pdf`/пустые байты; `extract_text_from_table` — CSV с BOM и `;`, CSV в cp1251, XLSX с shared strings + inlineStr + числами, XLSX без `sharedStrings.xml`, несколько листов в числовом порядке, `ValueError` на не-zip, пустой файл, `.xls`/`.pdf` и таблицу из одних пустых строк |
| `tests/integration/test_homework_api.py` | + 4 теста: `parse_homework_text` бросает `LLMUnavailableError` → **503** с нужным `detail`; `LLMParsingError` → **502**; падение `check_duplicate` → **503** (а не 500); ошибка LLM не пишет в БД (счётчики `homework_items`/`subjects` до/после) |

**Почему XLSX читается стандартной библиотекой.** XLSX — это zip с XML внутри
(`xl/sharedStrings.xml` + `xl/worksheets/sheet*.xml`), и ради двух файлов тянуть
в venv `openpyxl` незачем: `zipfile` + `xml.etree.ElementTree` дают ровно то,
что нужно, — текст ячеек. Цена решения осознанна: не разворачиваются объединённые
ячейки, не разбираются стили/форматы и даты приходят числами (Excel-сериал), а
формулы читаются по кэшированному `<v>`. Для расписания этого достаточно —
дни недели и предметы там строки. Позиции колонок держит атрибут `r` ячейки
(«C5» → 2), поэтому пустые ячейки не сдвигают соседние значения; совсем пустые
строки в текст не попадают.

**Почему таблица читается кодом, а не моделью.** CSV/XLSX — детерминированный
формат: строки и колонки разбираются без ошибок распознавания. Модель получает
уже готовый текст, и результат не зависит от того, «увидела» ли она границы
ячеек (та же логика, что у автодедлайна 10.2: код считает то, что считаемо,
LLM — только смысл).

**Почему weekly форсит `every` кодом.** Бэкенд 13.2 отклоняет слоты `odd`/`even`
в еженедельном режиме с 400. Если бы модель в таком режиме всё-таки вернула
«чёт», импорт падал бы целиком на первой же паре — а виноват был бы неверный
ответ модели, а не пользователь. Поэтому `_normalize_parsed_schedule`
принудительно ставит `every` — гарантия кодом, промпт только просит.

**Почему бот будет отдавать байты, а не `file_id`.** `parse_schedule_image`
принимает `bytes` + `mime_type`, а не Telegram-ссылку: llm-слой остаётся
провайдеро- и транспортонезависимым (правило 7 `AGENTS.md`), скачивание файла
из Telegram — работа бота (14.3). Валидация mime-типа и пустых байтов стоит до
вызова LLM, поэтому «не картинка» не стоит денег.

**Почему канонизация предмета продублирована, а не импортирована из `crud`.**
Правило одно (trim + заглавная первая буква, Шаг 9.1), но импорт `crud` затянул
бы в llm-слой зависимость от слоя БД — а он должен оставаться заменяемым вместе
с провайдером. Копия — четыре строки, зато граница слоёв цела; в комментарии к
`_canonical_subject` указано, откуда правило.

**Находка живого смоука: дефолтная модель на время проверки отдавала 503.** Два
прогона подряд (каждый — 3 попытки) вернули `503 UNAVAILABLE: This model is
currently experiencing high demand`, и это **правильно** превратилось в
`LLMUnavailableError` — новая ветка отработала вживую, без единой правки кода.
Смоук тогда прогнан на `gemini-3.5-flash-lite` (аргумент скрипта), а через
несколько минут `gemini-3.1-flash-lite` ожила и дала на том же тексте те же
четыре слота уже без переопределения модели. То есть 503 был временным сбоем
провайдера, а не проблемой шага.

Живой smoke на реальном Gemini (не тест, скрипт временный и удалён).
**Текст** «Понедельник: математика, физика (чёт). Среда:
русский язык, история (нечёт)»: `biweekly` → `[(0, 'Математика', 'every'),
(0, 'Физика', 'even'), (2, 'Русский язык', 'every'), (2, 'История', 'odd')]`;
`weekly` → те же четыре пары, но **все** с `every` (форс кодом сработал, модель
послушно вернула «чёт»/«нечёт»). **CSV** (utf-8-sig, `;`): `extract_text_from_table`
дал `День | Предмет | Неделя` + 4 строки, `parse_schedule_text` поверх него —
те же четыре слота с правильными `even`/`odd`. **XLSX** (собран в памяти:
`Вторник | Химия | каждую`, `Вторник | Биология | чётная`) → `[(1, 'Химия',
'every'), (1, 'Биология', 'even')]`. Пустой текст → `[]` без вызова LLM.
**Фото**: минимальный валидный PNG, собранный вручную (`zlib` + `struct`), ушёл
в `parse_schedule_image` → `slots=[]` без ошибки API, то есть мультимодальный
запрос с `types.Part.from_bytes` принят настоящим Gemini (читать на пустой
картинке нечего — это и есть ожидаемый ответ).

Записано в `## Технический долг`: закрыт пункт 13.2 про транспортные ошибки и
маппинг LLM-ошибок в 503; добавлены примечания про `.xls`, объединённые ячейки
и отсутствие HTTP-эндпоинта импорта (14.2).

## Архитектурные решения

Раздел собирает сквозные решения, а не историю по шагам: до Шага 6 архитектура
отдельно не фиксировалась и здесь восстанавливается по коду и журналу.

### Процесс и границы

- **Один шаг — один диф**: движение маленькими шагами, каждый подтверждается отдельным коммитом (`Step N: ...`); крупные шаги предварительно разбиваются на подшаги (Шаг 8 → 8.1–8.4).
- **Тест на каждую фичу** — требование `AGENTS.md`; тесты не ходят в сеть: клиент LLM, `check_duplicate` и HTTP-транспорт бота инжектятся/мокаются.
- **Тесты делятся на уровни**: `tests/unit/` — чистая логика на SQLite in-memory (`StaticPool`), `tests/integration/` — `TestClient` с подменённым `get_db`. Фикстура `client` живёт в `tests/integration/conftest.py` (общая для API-тестов).
- **Конфиг — только через pydantic-settings из `.env`**; секреты в репозиторий не попадают, в git — только `.env.example`. Бэкенд и бот — разные процессы, у каждого свой `Settings` (`backend/app/config.py`, `bot/config.py`); дублирование конфиг-классов для MVP принято осознанно.

### Ядро, БД, миграции

- **Sync SQLAlchemy 2.0** — по обоснованию из `AGENTS.md` (малая нагрузка, простота).
- **`Base` живёт в `models.py`**, а не в `db.py` — на него ссылается Alembic.
- **Alembic URL инжектится в `env.py`** из настроек; `%` экранируется, чтобы не сломал configparser. `alembic.ini` не хранит URL.
- **`onupdate=func.now()`** у `updated_at` — клиентская логика SQLAlchemy, в DDL не попадает (в миграции только `server_default=now()`).
- **Схема БД меняется только миграцией** (правило 4 `AGENTS.md`), `alembic check` должен быть чистым.
- **docker-compose** читает `POSTGRES_USER/PASSWORD/DB` из `.env` с дефолтами `postgres/postgres/miracle`, не засоряя `.env.example` лишними ключами.

### LLM-слой (правило 7 `AGENTS.md`)

- **Единственная точка входа к провайдеру — `llm/client.py`**; парсер и дедуп ходят только туда (в тестах — подменой), роутеры и бот вызывают `parse_homework_text`/`check_duplicate`, а не SDK.
- **Structured output**, а не ручной парсинг JSON: `response_mime_type="application/json"` + `response_schema`; ответ дополнительно валидируется pydantic.
- **Внутренний контракт LLM отделён от HTTP-схем**: `llm/schemas.py` (`ParsedHomework`, `DuplicateCheckResult`) vs `app/schemas.py` (схемы API).
- **Ошибки LLM не глотаются**: невалидный/пустой ответ → `LLMParsingError` с `raw_response`; недоступность API (503/429 после ретраев) → `LLMUnavailableError`. Разные причины — разные исключения.
- **Retry вынесен в общий декоратор `_retry_transient`** (3 попытки, экспоненциальная задержка, только 503/429) — парсер и дедуп используют одну политику. `429` ретраится как `ClientError` (в google-genai класс выбирается по HTTP-коду), поэтому предикат проверяет `isinstance(APIError) and code in (503, 429)`.
- **Retry-тесты без реальных пауз**: autouse-фикстура подменяет `wait` на `wait_none()` — логика повторов не трогается. Имя модели — в константе `DEFAULT_MODEL`.
- **Дедуп только для заданий с определённым предметом**; пустые candidates → LLM не вызывается; `duplicate_of_id` вне списка candidates трактуется как `None` (защита от галлюцинации). `is_duplicate` — поле ответа, не БД.
- **Предмет обобщается, а не сужается, и `known_subjects` — подсказка, а не источник истины** (Шаг 9.1): промпт требует общепринятую ОБЩУЮ форму («математика»/«матан» → «Математика», «физра» → «Физкультура»), вузовские специализации — только если пользователь назвал их сам. Список предметов группы влияет лишь на написание уже выбранного предмета ТОЙ ЖЕ общности; в промпте есть явный контрпример про «матан» и «Математический анализ», потому что одного правила «не сужай» модели не хватило — живой smoke показал, что узкое название из списка перебивает общее правило.

### LLM: устойчивость и разбор расписания (Шаг 14.1)

- **Ретрай покрывает и транспорт, а не только ответы API**: `_is_transient_error` — это «`httpx.TransportError` ИЛИ `APIError` 503/429». Живой чек 13.2 поймал `RemoteProtocolError` (сервер закрыл соединение), и это самый частый отказ при плохой сети; повтор такого обрыва поднимает надёжность больше, чем любой промпт. Ошибка после всех попыток оборачивается в `LLMUnavailableError` — клиенты видят одно исключение на все временные сбои.
- **Один вызов LLM на все четыре сценария**: `_generate_with_retry(client, *, contents, system_instruction, response_schema)` + `_call_llm_and_parse`. Параметры только по ключу — перепутать `contents` с `system_instruction` нельзя, а новая фича (расписание, фото, будущие парсеры) не копирует retry-политику и обработку ошибок, а переиспользует её. `contents` принимает как строку, так и список частей — поэтому текст и изображение идут одним путём.
- **503 и 502 — разные ошибки, а не один 500** (маппинг в `_call_llm`): 503 значит «модель временно недоступна, повтори позже» (после ретраев или сетевого обрыва), 502 — «модель ответила, но ответ не разобрался». Для бота это разные тексты, а для мониторинга — разные причины; один 500 скрывал бы обе (техдолг 13.2). Маппинг живёт в роутере, а не в `llm/`: слой LLM не знает про HTTP (правило 7 `AGENTS.md`).
- **Таблица читается кодом, а модель получает текст**: CSV/XLSX — детерминированный формат, разбор ошибок распознавания там не нужен (как автоделайн 10.2). Цена — свой XLSX-читатель в 80 строк вместо зависимости `openpyxl` в venv: для четырёх сотрудников проекта важнее не тащить пакет, чем поддержать стили и формулы, которые на расписание не влияют.
- **Гарантия «weekly → every» — в коде, а не в промпте**: бэкенд 13.2 отклоняет `odd`/`even` в еженедельном режиме с 400, и один непослушный слот модели обрушил бы импорт всего расписания. Нормализация — тот же приём, что `_enforce_clarification_contract` в 3: модель просят, а код гарантирует.
- **Изображение — байты + mime_type, а не Telegram `file_id`**: `parse_schedule_image` не знает, откуда взялась картинка (правило 7), а бот в 14.3 сам скачает файл. Mime-тип и пустые байты проверяются до вызова LLM — «не картинка» не тратит квоту.

### Модель групп и прав (Шаги 6–7)

- **`invite_code` — пропуск в группу, поэтому `secrets.choice`, а не `random`**: алфавит без похожих `O/0`, `I/1/L`, 7 символов; `_generate_unique_invite_code` ретраит при коллизии и честно падает `RuntimeError`, а не зацикливается.
- **Владелец группы — это роль, а не флаг юзера**: `Group.owner_user_id` (FK на `users`) вместо прежнего `is_starosta`. Право публикации — отдельный `User.can_post`; `user_can_post` = владелец **или** `can_post`.
- **Модель «один юзер — одна группа»**: `User.group_id` nullable (юзер существует раньше группы), `join_group_by_code` **всегда** перезаписывает `group_id`, замещая членство; владение группой при этом не теряется.
- **`can_post` при вступлении зависит от политики**: `join_group_by_code` ставит `can_post = (posting_policy == "everyone")`; `grant_can_post_to_all_members` — массовая выдача; `set_posting_policy` валидирует значение (`ValueError`).
- **Две FK между `groups` и `users` → обязательный `foreign_keys=`**: без него SQLAlchemy не выбирает join-путь; указан в `Group.users`/`Group.owner` и `User.group`/`User.owned_groups`.
- **FK-цикл `groups ↔ users` ломает линейный `DELETE`** — для сброса нужен `TRUNCATE ... CASCADE`.
- **Миграция Шага 6 не содержит `DELETE` и не переносит данные**: инвайт-код и владельца нельзя синтезировать из старого `chat_id`; на деве миграция применяется на чистую БД (`docker compose down -v`).
- **`weekday`: 0 = понедельник … 6 = воскресенье**; диапазон не проверяется констрейнтом (валидация — сервисный слой, как и `posting_policy`).

### Режимы расписания и чётность недель (Шаги 13.1–13.3)

- **Якорь чётности — понедельник НЕЧЁТНОЙ недели, а не «дата с флагом»**: одной колонкой однозначно отвечаем на вопрос «какая неделя сейчас» для любой даты (`weeks_diff % 2 == 0` → нечётная). Второе поле-флаг и хранение произвольной даты дали бы два источника истины, которые могут разъехаться. Поэтому `current_week_parity="even"` при включении biweekly ставит якорь на `current_monday - 7 дней`.
- **Чётность считается по понедельникам, а не по дням**: любой день внутри недели (вт..вс) даёт чётность её понедельника, и якорь может быть любой датой своей недели — функция нормализует оба аргумента через `_week_monday`. Иначе дедлайн зависел бы от того, в какой день недели пришло сообщение.
- **Горизонт поиска занятия зависит от режима**: 7 дней в `weekly`, 14 в `biweekly`. Полный цикл чередования — две недели; при горизонте 7 `even`-слот текущей чётной недели не находился бы никогда, и задание молча оставалось бы без срока. Константы `WEEKLY_LOOKAHEAD_DAYS`/`BIWEEKLY_LOOKAHEAD_DAYS` вместо литералов в цикле.
- **Режим — свойство группы, а не слотов**: переход в `weekly` не удаляет ни `odd`/`even`-слоты, ни `parity_anchor`. Случайное переключение не должно стирать расписание, а возврат в `biweekly` не должен требовать заново вводить чётность. Обратная сторона — в `weekly` слоты odd/even молчат (только `every`), и это закреплено тестом.
- **`biweekly` без якоря не роняет расчёт**: если якоря нет (такое возможно только прямым апдейтом в БД), функция считает как `weekly` — дедлайн лучше не дать, чем упасть на `None` в `get_week_parity`.
- **Уникальность слота включает `week_type`**: «физкультура в понедельник» на чётной и на нечётной неделе — два разных занятия, а не дубль. Внутри одного типа недели идемпотентность сохранена, и `POST /schedule` (13.2) её сохранил: повтор с тем же `week_type` возвращает тот же слот.
- **Валидация режимов и типов недели — в CRUD (`ValueError`), а не в констрейнте и не в схеме**: как у `posting_policy` и `weekday`. В 13.1 роутеры не тронуты, поэтому единственное место проверки — сервисный слой; 13.2 превратил `ValueError` в 400 и добавил Literal-валидацию в схемы (мусор в `schedule_mode`/`current_week_parity`/`week_type` → 422 до эндпоинта).
- **Миграция совместима со старыми данными**: новые колонки добавляются с `server_default` (`weekly`/`every`), существующие группы и слоты не требуют переноса. `downgrade` теряет недельную специализацию, поэтому перед возвратом старого констрейнта схлопывает дубли (`MIN(id)` на `group/weekday/subject`) — иначе откат падал бы на реальных данных.
- **Расширение контракта 13.2 не ломает старых клиентов**: `week_type` в запросе и ответе — со значением по умолчанию `"every"`, `schedule_mode`/`current_week_parity` в `GroupStatusOut` — с дефолтами `"weekly"`/`None`. Это pydantic-дефолты, а не обязательные поля: бот версии 12.2 продолжает работать до 13.3 без единой правки, а старые payload'ы `POST /schedule` не начинают требовать новое поле.
- **Слоты `odd`/`even` в `weekly` отклоняются на входе (400), а не игнорируются**: `get_next_lesson_date` в еженедельном режиме смотрит только `every`, поэтому сохранённый «мигающий» слот не дал бы дедлайна и выглядел бы как поломка расчёта. Отказ переносит ошибку в момент, когда её видно, и не оставляет в БД необъяснимых строк. Существующие `odd`/`even`-слоты при переходе в `weekly` не удаляются (решение 13.1) — их судьба решается в UI 13.3.
- **`week_type` отдаётся всегда, в том числе для `every`**: развилка «поле только когда не `every`» заставила бы каждого клиента различать два вида ответа и подставлять дефолт, то есть дублировать правило бэкенда. Одно правило без ветвлений дешевле, чем экономия 10 байт.
- **Чётность текущей недели — вычисляемое поле ответа, а не колонка БД** (как `deadline_from_schedule` в 10.2 и просрочка в 11.2): оно зависит от «сегодня», поэтому сохранённое значение устарело бы на следующий день. Поэтому `current_week_parity` считает бэкенд через `crud.get_week_parity(date.today(), parity_anchor)` и отдаёт в двух местах — статусе группы и ответе `POST /schedule/mode`; сырой `parity_anchor` наружу не выходит, клиенту нужен ответ «какая неделя сейчас», а не точка отсчёта.
- **`POST /schedule/mode` — POST по тому же принципу, что `POST /schedule/delete` и `POST /groups/leave`**: у бота один простой метод клиента вместо набора HTTP-глаголов, а режим расписания логично живёт рядом с остальными операциями над расписанием. Проверки те же, что у соседних эндпоинтов: `_resolve_member` (404) → `_require_owner` (403) → `ValueError` из CRUD как 400.
- **Валидация значений осталась в CRUD и схемах, а не в констрейнтах**: `ScheduleMode`/`WeekParity`/`WeekType` — Literal'ы, поэтому мусор даёт 422 до эндпоинта, а правило «biweekly требует чётность» по-прежнему живёт в `set_group_schedule_mode` (`ValueError` → 400) — одна точка правды для HTTP и будущего бота.
- **Бот не считает чётность сам** (Шаг 13.3): `schedule_mode` и `current_week_parity` берутся из `GET /groups/me` (`GroupStatusOut`) и из ответа `POST /schedule/mode`. Своей арифметики «какая неделя сейчас» у бота нет — якорь чётности подразумевает одно правило на проект, а вторая копия молча разъедется при любой правке. По той же причине наружу не отдаётся `parity_anchor` (13.2).
- **Статус группы читается через `.get` с дефолтами** (`weekly`/`None`), а не по ключу: бот версии 12.2 обязан работать с ответом, где новых полей ещё нет, а тестовые моки не должны падать `KeyError` при добавлении поля в контракт.
- **Шапка режима печатается только в `biweekly`**: еженедельное расписание — режим по умолчанию, и строка «📅 Режим: 1 неделя» в каждом сообщении была бы шумом. В `biweekly` чётность идущей недели нужна прямо в шапке, потому что от неё зависит, какие пары на этой неделе реально проходят.
- **Пометки «(нечёт)»/«(чёт)» — вычисляемое свойство ответа, а не поле БД** (как просрочка в 11.2 и `deadline_from_schedule` в 10.2): форматтер выводит их из `week_type`, который уже приходит с 13.2. Отсутствие `week_type` трактуется как `every` — старые ответы не должны печатать пометку.
- **Тип недели спрашивается отдельным шагом, а не парсится из свободного текста**: как и день недели в 10.3, он передаётся кнопкой (`sched_wtype:even`), поэтому «физра по чётным» не нужно угадывать из названия предмета. В `weekly` шага нет вообще — бот физически не может отправить `odd`/`even`, и отказ бэкенда 400 (13.2) остаётся защитой от старых кнопок в истории чата, а не путём пользователя.
- **Режим запоминается в FSM на входе в добавление, но после записи перечитывается из статуса группы**: на шаге выбора дня он нужен, чтобы решить, спрашивать ли тип недели (лишний HTTP-запрос там ни к чему), а при перерисовке после добавления/удаления — чтобы шапка `biweekly` не пропала, даже если режим успели сменить с другого устройства. Один источник правды (статус группы) при одном сохранённом снимке для ветвления — компромисс без дублирования правил.
- **Смена `biweekly → weekly` предупреждает текстом, а не блокируется** (Шаг 13.3): пояснение «ℹ️ Пары с пометкой (чёт)/(нечёт) не учитываются в сроках…» печатается внизу расписания, пока в нём есть такие слоты. Запрещать переход нельзя — режим меняется туда-обратно (например, на каникулах), а данные 13.1 сознательно не стирает; конвертация `odd`/`even` в `every` автоматически была бы необратимой потерей смысла слота, поэтому её нет.

### Слои API и CRUD (Шаги 4, 7, 10.1–10.2, 11.1, 12.1)

- **CRUD без глобального состояния и без `commit()`**: каждая функция принимает `Session`, делает только `flush()`, коммит — за роутером. Так проще тестировать на SQLite.
- **Роутеры тонкие**: резолвинг сущностей, коды ответов и проверка прав — на HTTP-слое (`_require_owner` → 403, `user_can_post` → 403, `_get_user_or_404`).
- **Сортировка списка ДЗ** — `subject.name NULLS LAST`, `deadline NULLS LAST`, затем `created_at`; задания без предмета уезжают в конец.
- **Повторное создание группы для юзера, уже состоящего в группе — 409** с кодом текущей группы; создать новую можно только при `group_id IS NULL`. `POST /groups/join` на неверный код — **404** (кода-ресурса нет), не 400.
- **`POST /groups/leave` / `crud.leave_group` не удаляет группу**, даже если выходит владелец: `owner_user_id` сохраняется, группа может осиротеть. Для MVP осознанно (нет передачи владения/каскада). `leave_group` возвращает `False`, а не исключение.
- **`GET /homework` отдаёт 404, а не `[]`** при неизвестном юзере/без группы — явная ошибка честнее пустого списка.
- **`GET /groups/members` — только для владельца**: состав группы не показывается рядовому участнику (403). `can_post` в `MemberOut` — фактическое право (флаг **или** владелец), как в `GroupStatusOut`, а не сырое поле `User.can_post`: владелец, вышедший из группы и вернувшийся по коду, получает `can_post=False` по политике, хотя публиковать всё равно может.
- **Порядок состава группы считается в SQL, а не в Python**: `CASE` «владелец первым», затем `created_at`, затем `id`. Добивка по `id` нужна потому, что `created_at` берётся из `server_default=now()`, а у SQLite секундная точность — без неё два участника, вступившие в одну секунду, шли бы в произвольном порядке.
- **Сопоставление предмета по имени — регистронезависимое и с trim, но в Python, а не в SQL** (Шаг 9.1): `lower()`/`trim()` на стороне БД работали бы в Postgres и молча ломались в тестах на SQLite, где встроенный `lower()` не знает кириллицы. Предметов в группе единицы, поэтому полный проход по ним дешевле такой ловушки. Уникальность `(group_id, name)` в БД остаётся точной — нормализация на входе, а не констрейнт. Канонизация трогает только первую букву: `capitalize()` испортил бы аббревиатуры («ОБЖ» → «Обж»).
- **Разбор и запись разделены на два эндпоинта** (Шаг 9.2): `POST /homework/draft` — чистый разбор, `POST /homework` — сохранение подтверждённого. Причина не косметическая: пока запись шла до ответа пользователю, мусор («машина», «Говно») оставался в списке даже когда модель просила уточнение. Теперь до подтверждения в БД не появляется ничего, а «отменить» черновик можно, просто не вызывая confirm.
- **Черновик не пишет в БД вообще — ни `commit`, ни `flush`** (Шаг 9.2): поэтому в нём используется `crud.find_subject_by_name` (read-only), а не `get_or_create_subject`. Проверять это через `TestClient` недостаточно: flush без commit не виден снаружи, потому что сессия закрывается с откатом, — поэтому есть отдельный тест прямым вызовом эндпоинта, где счётчики читаются в ТОЙ ЖЕ сессии.
- **`POST /homework` не вызывает LLM** (Шаг 9.2): разбор уже сделан в черновике, а пользователь мог его отредактировать, поэтому подтверждение — просто запись переданных полей. Заодно это убирает целый класс отказов: сохранение больше не зависит от доступности Gemini.
- **`duplicate_of_id` в confirm — это идемпотентность, а не повторная проверка**: если id существует **в этой же группе**, возвращается существующее задание с `is_duplicate=True` и новая строка не создаётся. Чужое задание (другая группа) и несуществующий id — не дубликат, создаётся новое. Само решение «это дубль» принимает только черновик через `check_duplicate`, confirm ему доверяет. **Поэтому черновик обязан вернуть id, а не только флаг** (исправлено в 9.3): без `duplicate_of_id` в `HomeworkDraftOut` бот слал `None`, и подтверждение дубликата создавало вторую запись — то есть защита от дублей молча отключалась на самом интересном сценарии. Флаг и id — часть одного контракта, и живая проверка это поймала, а тесты с моками — нет.
- **Список предметов группы — не закрытый перечень** (исправлено в Шаге 9.2): правка 9.1 удалила из промпта разрешение возвращать новый предмет, и модель начала отвечать `subject=null` на любой предмет, которого нет в списке («астрономия не входит в список изучаемых вами дисциплин») — то есть новый предмет стало невозможно добавить. A/B на живом Gemini дал 3/3 отказа без фразы и 0/3 с ней. Урок: правило «не сужай» и разрешение на новый предмет — разные правила, и второе нельзя терять при переписывании первого.
- **Расписание: чтение — всем участникам, правка — только владельцу** (Шаг 10.1). `GET /schedule` доступен любому члену группы (расписание нужно всем, как и список ДЗ), а `POST /schedule` и `POST /schedule/delete` — только владельцу (`_require_owner` → 403). 404 на неизвестного юзера и на юзера без группы — на всех трёх эндпоинтах, как в остальном API.
- **Удаление слота — `POST /schedule/delete`, а не `DELETE`** (Шаг 10.1), по образцу `POST /groups/leave`: у бота останется один простой метод клиента вместо набора HTTP-глаголов. Тело — `{telegram_user_id, entry_id}`, ответ — `{"deleted": true}`.
- **`delete_schedule_entry` ищет слот вместе с `group_id`** (Шаг 10.1): проверка владения — часть запроса, а не отдельная проверка перед удалением, поэтому чужой слот нельзя удалить, даже зная его `id`. Ответ на чужой/несуществующий слот одинаковый — 404.
- **Предмет слота задаётся именем, а не `subject_id`** (Шаг 10.1): `POST /schedule` принимает `subject: str` и идёт через `get_or_create_subject`, то есть наследует нормализацию 9.1 («  математика  » попадает в существующую «Математика», новый предмет канонизируется). Имя из одних пробелов возвращает `None` → 400. Наружу `subject_id` не отдаётся: `ScheduleEntryOut.subject` — строка, как `HomeworkOut.subject`.
- **Порядок расписания — `weekday → id`** (Шаг 10.1): внутри дня сортируем по id слота (порядок добавления), а не по `subject_id` — он зависит от момента создания предмета и не отражает ничего осмысленного. Предмет подгружается `joinedload`, чтобы `entry.subject.name` не давал по запросу на строку.
- **`weekday` валидируется схемой, а не констрейнтом** (Шаг 10.1): `Field(ge=0, le=6)` даёт 422 на −1/7. В БД диапазона нет — как и у `posting_policy`, валидация живёт в сервисном слое, чтобы не плодить миграции на каждое правило.
- **Срок по расписанию считает код, а не LLM** (Шаг 10.2): расписание уже лежит в БД точным `weekday`, и просить модель «угадать дату по расписанию» значило бы добавить второму вызову источник ошибок там, где ответ детерминирован. Поэтому `parse_homework_text` возвращает только то, что сказал пользователь, а подстановку делает `crud.get_next_lesson_date` в роутере черновика. Промпт и `llm/` не менялись.
- **Ближайшее занятие ищется строго ПОСЛЕ сегодняшнего дня** (Шаг 10.2): перебор идёт по `d` в 1..7, `d=0` не рассматривается никогда. Иначе задание, выданное в день занятия, получало бы срок «сегодня» — то есть просроченный уже в момент создания, а дедлайн-напоминания (10.3) будили бы пользователя в тот же вечер. Единственный слот в тот же день недели даёт ровно +7 дней, и это закреплено тестом.
- **`deadline_from_schedule` — свойство ответа, а не колонка БД** (Шаг 10.2): флаг говорит боту «дату подобрал сервис, объясни это пользователю» и живёт только в `HomeworkDraftOut`; в подтверждённое задание уходит просто `deadline`. Новая колонка потребовала бы миграции ради UI-подсказки — после подтверждения источник срока ни на что не влияет. Подтверждение по-прежнему доверяет переданным полям: если пользователь не согласен с датой — это повод для отдельной фичи редактирования черновика, а не для «исправления» в confirm.
- **Явный срок пользователя всегда приоритетнее расписания** (Шаг 10.2): подстановка включается только при `parsed.deadline is None`. Пользователь, написавший «к завтра», не должен получить дату занятия, и наоборот — молчание про срок не должно оставлять задание без даты, если предмет стоит в расписании. Это же правило делает поведение предсказуемым при уточнениях: срок появился в уточнении → он и побеждает.
- **Вычисление срока не нарушает read-only черновик** (Шаг 10.2): `get_next_lesson_date` — обычный `select` по `schedule_entries`, без `flush`/`commit`; предмет ищется `find_subject_by_name`, а не `get_or_create_subject`. Поэтому «новый предмет» (ещё не в БД) автоматически остаётся без автодедлайна: слотов у него быть не может, а создавать предмет черновику нельзя.
- **Поиск и морфология считаются в Python, а не средствами СУБД** (Шаг 11.1): тесты идут на SQLite in-memory, где нет `pg_trgm`/`tsvector`, а встроенный `lower()` не знает кириллицы. Любое SQL-решение (`ILIKE`, `similarity()`, `to_tsvector`) работало бы в Postgres и молча ломало тесты — та же ловушка, что в 9.1 с сопоставлением предметов. Поэтому нормализация текста, разбиение на слова, общая основа и триграммы живут в `crud.py` и дают одинаковый результат на обоих диалектах. Цена — полный проход по заданиям группы в памяти; для MVP-групп (десятки заданий) это дешевле ловушки диалекта, а переезд на `pg_trgm` станет отдельным шагом, когда появится реальная нагрузка.
- **Правило 7 дней — граница «актуальное/архив», а не «сегодня/просрочено»** (Шаг 11.1): задание, сданное вчера или позавчера, всё ещё нужно видеть в списке — иначе оно исчезает ровно тогда, когда его ещё можно доделать. Отсюда `deadline >= today - ARCHIVED_GRACE_DAYS`: срок, прошедший не более недели назад, остаётся актуальным. `deadline IS NULL` попадает в актуальные всегда: без срока задание не бывает просроченным. Задания с дедлайном ровно на границе (today − 7) ещё видны — это закреплено тестом.
- **Дата отсчёта инъектируется (`today`), а не берётся внутри** (Шаг 11.1): иначе unit-тест на границу 7 дней зависел бы от календаря и «зеленел/краснел» от дня запуска. По той же причине общий тестовый срок `PARSED.deadline` в интеграционных тестах стал относительным (`today + 30 дней`): фиксированная дата со временем уезжает в архив, и обычный тест списка начинает падать не из-за кода.
- **Поиск игнорирует фильтр архива** (Шаг 11.1): `search_homework` берёт ВСЕ задания группы. Иначе старую работу нельзя было бы найти вообще — а именно её чаще всего и ищут («когда сдавали сочинение?»). Это осознанное расхождение со `list_homework`, и оно закреплено отдельным тестом.
- **Триграммы — фолбэк, а не второй основной сигнал** (Шаг 11.1): нечёткое сравнение включается только когда ни одно слово запроса не совпало точно/по основе. Иначе опечаточное совпадение конкурировало бы с точным по одной шкале, и точное попадание могло бы оказаться ниже. Поэтому у оценочной функции два непересекающихся режима, а не сумма двух весов.
- **Триграммы сравниваются по лучшему слову, а не по всему тексту** (Шаг 11.1): у длинного описания («написать сочинения по картине») триграммы всего текста размываются, и «сачинение» до них не дотягивалось (≈0.12 при пороге 0.25). Сравнение «слово запроса → лучшее слово задания» дало ≈0.4 — то есть выбор метрики здесь не косметика, а условие работоспособности.
- **Поиск не смотрит на `raw_text`** (Шаг 11.1): в выдаче пользователь видит предмет и описание, поэтому искать по тексту, которого он не видит, странно; исходная формулировка к тому же содержит служебные слова («до пятницы»), которые дают шум.
- **Вложения хранятся как Telegram `file_id`, а не как файлы** (Шаг 12.1): бэкенд не скачивает и не хранит байты — в `attachments` лежит ссылка, которую бот передаёт в `sendPhoto`/`sendDocument`. Отсюда два следствия: файлового хранилища и новых миграций не нужно (таблица была с Шага 2), но `file_id` живёт, пока живёт сообщение в Telegram, и удаление файла сделает ссылку нерабочей.
- **Вложения привязываются только при подтверждении** (Шаг 12.1): `Attachment.homework_item_id` not null, а черновик по правилу 9.2 не пишет в БД вообще — поэтому `POST /homework/draft` вложений не принимает, они идут сразу в `POST /homework` вместе с подтверждёнными полями.
- **Лимит и типы вложений проверяет схема, а не БД и не роутер** (Шаг 12.1): 6 вложений, пустой `file_id` и тип `"audio"` дают 422 до входа в эндпоинт, поэтому ни задания, ни вложений в БД не появляется. `ALLOWED_ATTACHMENT_TYPES` выводится из `Literal` через `get_args` — набор нельзя расширить в одном месте и забыть в другом. Констрейнта в БД нет, как у `posting_policy` и `weekday`: валидация живёт в сервисном слое.
- **Дубликат не перезаписывается вложениями** (Шаг 12.1): confirm с `duplicate_of_id` возвращает существующее задание ДО создания нового, поэтому файлы, приложенные к «повторному» сообщению, отбрасываются — иначе одно задание копило бы вложения от каждой попытки.
- **Порядок вложений — по `id`, и задаёт его сериализатор** (Шаг 12.1): `order_by()` у loader-опций (`selectinload`/`joinedload`) в SQLAlchemy 2.1 нет — проверено, `AttributeError`; а `order_by` в самом `relationship` потребовал бы правки `models.py`. Поэтому `selectinload` только грузит коллекцию одним запросом, а сортирует `_to_attachment_out` — одно правило сразу для confirm, списка, поиска и `GET /homework/{id}`.
- **`GET /homework/{homework_id}` фильтрует по группе в запросе, а не после выборки** (Шаг 12.1): `WHERE id = ? AND group_id = ?`, поэтому чужое задание неотличимо от несуществующего (404) и `file_id` чужой группы не утекает даже при угаданном id. Роут объявлен ПОСЛЕ `/search`: иначе `/homework/search` попал бы в `{homework_id}` и вернул бы 422 вместо результатов.


### Слой бота (Шаги 8.1–8.4в, 9.3–9.4, 10.3, 11.2, 12.2, 13.3)

- **Бот ходит в API только через `bot/api_client.py`** — хендлеры не собирают URL и не разбирают ответы; бот async (aiogram 3), клиент тоже async, бэкенд остаётся sync (общение по HTTP, а не в процессе).
- **Клиент тонкий и без логики ветвления**: он различает лишь «исключение» и «особое значение». Ожидаемые состояния → значения (`get_my_group`/`list_homework`: 404 → `None`, `leave_group`: 404 → `False`), всё остальное (409, 403, 400, 404 неверного кода) → `ApiError(status_code, detail)`; текст для пользователя выбирает хендлер.
- **Один общий ленивый `httpx.AsyncClient`**, а не клиент на запрос: httpx строит SSL-контекст (~1.1 с на Windows), из-за чего клиент на каждый вызов делал каждую функцию API секундной. Есть `close_client()` для остановки бота.
- **Клиент тестируется monkeypatch'ем `httpx.AsyncClient.get/post`** (respx в проекте нет); фикстура держит один клиент на модуль по той же SSL-причине.
- **Порядок аргументов `join_group` — `(telegram_user_id, full_name, invite_code)`**; ошибку в порядке поймал smoke на живых роутерах и закрепил тестом на payload.
- **Контракт клиента проверяется на реальных роутерах** (`httpx.ASGITransport(app)`), а не только на моках: совпадение имён полей запросов со схемами FastAPI на заглушках не ловится.
- **Онбординг через единый `/start` хендлер**: `CommandStart()` обрабатывает и обычный запуск, и deep-link (`command.args`). Пользователь всегда регистрируется через `register_user`, если уже состоит в группе — deep-link код игнорируется и выводится статус.
- **Единый статус группы `GroupStatusOut`**: бэкенд возвращает статус с флагами `is_owner` и `can_post` глазами запросившего пользователя, избавляя бота от лишних запросов за профилем пользователя.
- **Инъекция `bot_username` через aiogram workflow_data**: имя бота запрашивается один раз при старте через `bot.get_me()` и пробрасывается в polling, откуда aiogram передаёт его параметром в хендлеры без хардкода.
- **Изолированное тестирование aiogram без сети**: `FakeSession(BaseSession)` логирует отправки `SendMessage`, `EditMessageText` и callback-ответы, позволяя тестировать хендлеры через настоящий `dp.feed_update` с реальной валидацией фильтров и FSM-хранилища.
- **`Dispatcher` для тестов — боевой `bot.main.dp`**: aiogram бросает `RuntimeError`, если один `Router` (а он модульная константа) привязать к двум `Dispatcher`, поэтому `tests/unit/conftest.py` берёт диспетчер из `bot/main.py`, а не собирает свою копию. Побочный плюс: тесты идут через настоящую сборку роутеров, включая глобальный обработчик ошибок.
- **Форматирование вынесено в `bot/formatting.py` как чистые функции** без сети и Telegram: `format_homework_list` отдаёт готовый HTML и клавиатуру, что позволяет тестировать вывод без `Dispatcher` и держать хендлеры тонкими.
- **Диалог подтверждения — это FSM, а не «сохраню и потом исправлю»** (Шаг 9.3): `confirming` (показан предпросмотр с кнопками) и `waiting_for_clarification` (ждём уточнение текстом). Свободный текст принимается только в `StateFilter(None)`, поэтому в `confirming` он не превращается в новое задание — это закреплено отдельным тестом. В `waiting_for_clarification` тот же текст читается как уточнение, и повторный разбор идёт с ИСХОДНЫМ текстом плюс весь список уточнений: модель должна видеть их вместе, потому что уточнение бывает неполным («это математика» без даты).
- **Состояние выставляется только при успешном разборе** (Шаг 9.3): при ошибке `draft_homework` состояние сбрасывается, иначе после неудачного уточнения пользователь залип бы в `waiting_for_clarification` без черновика и без кнопок. Обратное правило у подтверждения: ошибка `save_homework` состояние НЕ сбрасывает — предпросмотр и кнопки остаются на месте, и «Всё верно» можно нажать повторно. Логика простая: не смогли показать предпросмотр — откатываемся в обычный режим; не смогли сохранить подтверждённое — даём повторить.
- **Кнопки подтверждения обязательно снимаются явной пустой клавиатурой** (Шаг 9.3): aiogram выбрасывает falsy-поля из запроса (`if not value: continue` в `aiohttp`-сессии), поэтому `reply_markup=None` не убирает клавиатуру — Telegram сохраняет прежнюю, и на обработанном черновике остались бы живые «✅ Всё верно». Отсюда `keyboards.empty_keyboard()`.
- **Ошибки бэкенда для колбэков отвечаются сообщением, а не alert'ом** (Шаг 9.3): в alert не приложить клавиатуру, а для 400 нужен `onboarding_keyboard()`. Поэтому общий `_api_error_text` отдаёт пару «текст + клавиатура», а `answer()` вызывается отдельно — просто чтобы снять «часики».
- **Порядок фильтров в хендлерах текста**: сначала `Command`, затем «свободный текст». Собственный фильтр «не команда» (`_is_not_command`) обязателен, иначе broad-хендлер с `F.text` перехватывал бы `/list` и `/start` (aiogram идёт по хендлерам роутера сверху вниз и останавливается на первом совпадении).
- **Список ДЗ — единый источник «сортировка по предметам»**: бэкенд `crud.list_homework` уже сортирует по предмету → дедлайну (NULLS LAST) → `created_at`, поэтому форматтер лишь группирует подряд идущие строки, не пересортировывая их.
- **HTML-экранирование обязательно**: и предмет, и описание приходят от LLM/юзера и подставляются в `parse_mode=HTML`, поэтому всё проходит через `html.escape`; обрезка описания делается до экранирования, чтобы не разрезать HTML-сущность.
- **Управление группой — отдельный роутер `members.py`**, хотя `api_client` умел `set_member_permission`/`set_policy` с 8.1: команда и колбэки — новая функциональность, а не правка приёма ДЗ.
- **`callback_data` кнопки участника несёт НОВОЕ значение права, а не текущее** (`perm:<id>:1` при `can_post=False`): сама кнопка уже показывает текущее состояние (✅/🚫), и такое кодирование избавляет хендлер от чтения состояния.
- **Уведомление о выданном праве — «best effort»**: `callback.bot.send_message` в личку падает, если участник ни разу не открывал бота (`TelegramForbiddenError`), поэтому ошибка логируется и глотается, а список перерисовывается в любом случае.
- **Имя участника экранируется только в тексте сообщения**: Telegram не разбирает HTML в подписях инлайн-кнопок, поэтому в кнопке имя обрезается, но не экранируется (иначе «&amp;» показывался бы буквально). В 8.4в то же правило применено и к кнопкам списка ДЗ — раньше они экранировались.
- **Глобальный обработчик ошибок — «сеть безопасности», а не часть логики хендлеров** (`bot/handlers/errors.py`): любая необработанная ошибка логируется со стеком и превращается в понятный ответ пользователю, поэтому падение одного апдейта не останавливает polling. Побочный эффект: тест Шага 8.3, ожидавший, что неожиданный `TelegramBadRequest` прорвётся наружу, переписан — теперь его ловит этот обработчик.
- **Стек логируется через `exc_info=exception`, а не `logger.exception`**: обработчик ошибок вызывается из middleware, и полагаться на «мы внутри `except`» не хочется — явный `exc_info` печатает стек всегда.
- **`ping_backend()` на старте — предупреждение, а не блокировка**: `GET /health` возвращает `True`/`False` (сетевая ошибка и не-2xx — это `False`), при `False` бот всё равно стартует, потому что бэкенд может подняться позже.
- **Освобождение ресурсов в `finally`**: `api_client.close_client()` и `bot.session.close()`. `start_polling` тоже закрывает сессию (`close_bot_session=True` по умолчанию), но повторный `close()` идемпотентен — явная остановка надёжнее, чем надежда на внутреннее поведение.
- **Меню команд публикуется только для личных чатов** (`BotCommandScopeAllPrivateChats`): бот работает в личке, групповые чаты игнорирует.
- **Кнопки подтверждения привязаны к сообщению-предпросмотру** (Шаг 9.4): id предпросмотра лежит в FSM (`draft_message_id`) и сверяется с `callback.message.message_id`. Причина: после «🔄 Уточнить» предыдущий предпросмотр остаётся в чате с живыми на вид кнопками, а `callback_data` (`hw:confirm`) одинаков у всех черновиков — без сверки нажатие на старом сообщении сохранило бы (а `hw:cancel` — отменило) НОВЫЙ черновик, которого на этом сообщении пользователь не видел. `hw:clarify` данные состояния не перезаписывает, поэтому во время `waiting_for_clarification` кнопки того же предпросмотра продолжают работать («передумал уточнять — подтверждаю»). Заодно предпросмотр отправляется до записи состояния: падение `sendMessage` больше не оставляет пользователя в `confirming` без сообщения.
- **Предел раундов уточнения проверяется на входе в состояние** (Шаг 9.4): `MAX_CLARIFICATION_ROUNDS = 5`, проверка в `hw:clarify` — единственном способе попасть в `waiting_for_clarification`, поэтому в `handle_clarification_text` её нет. На лимите состояние и черновик НЕ сбрасываются (в отличие от ошибки разбора): пользователь может подтвердить уже разобранное, иначе готовый черновик терялся бы просто из-за счётчика.
- **Тестовая заглушка Telegram отдаёт `Message` на `SendMessage`** (Шаг 9.4): раньше `FakeSession` возвращал `None`, потому что ни один хендлер не смотрел на результат отправки. С появлением `draft_message_id` это перестало быть верным, и заглушка приведена к поведению реального API — у каждого сообщения свой `message_id`.
- **Клавиатуру расписания собирает форматтер, а не хендлер** (Шаг 10.3, расширено в 13.3): `format_schedule(entries, is_owner, schedule_mode, current_week_parity)` возвращает `None` вместо кнопок для участника и полный набор кнопок для владельца (удаление по слотам, добавление и управление режимом). Роль приходит из `get_my_group` (уже есть `is_owner` с 8.2), отдельного запроса за правами боту не нужно — но бэкенд всё равно проверяет владение независимо, и `sched_add:start`/`sched_mode:biweekly` тоже перепроверяют `is_owner`: кнопка могла остаться в истории чата после смены роли.
- **Добавление предмета — два шага, а в режиме «две недели» три** (Шаг 10.3, третий шаг — 13.3): день выбирается кнопкой (`sched_day:<0..6>`), поэтому номер `weekday` не нужно парсить из свободного текста и нельзя ошибиться с названием дня; в `biweekly` между днём и названием стоит выбор типа недели (`sched_wtype:<every|odd|even>`) — по той же причине: «физра по чётным» не должна угадываться из названия предмета. В состоянии `waiting_for_subject` лежат день и тип недели, а текст пользователя уходит как есть в `POST /schedule` — нормализация предмета («  математика  » → «Математика») остаётся на бэкенде, у бота второй копии этого правила нет. Текст в этом состоянии перехватывается роутером расписания, который подключён ПЕРЕД роутером ДЗ, — иначе broad-хендлер свободного текста увёл бы «Химия» в разбор домашнего задания.
- **Состояние расписания сбрасывается по-разному, и это осознанно** (Шаг 10.3): `/schedule` сбрасывает FSM всегда (команда начинает заново), `400` от бэкенда и пустая строка состояние НЕ сбрасывают (человек просто повторит название, день уже выбран), а `403`/сеть — сбрасывают (продолжать нечего). Ошибка обновления списка ПОСЛЕ успешного `add_schedule_entry` состояние тоже не восстанавливает: слот уже создан, поэтому бот честно пишет «Предмет добавлен в расписание.» без картинки, а не притворяется, что ничего не произошло.
- **Пометка «(по расписанию)» живёт только в тексте предпросмотра** (Шаг 10.3): `deadline_from_schedule` из 10.2 не влияет ни на подтверждение, ни на сохранение — в `POST /homework` уходит обычный `deadline`. Флаг объясняет пользователю, откуда дата, а в подтверждённое задание источник срока не переносится (см. архрешение 10.2 о том, почему это не колонка БД).

- **Просрочка — вычисляемое свойство, а не поле API** (Шаг 11.2): `HomeworkOut` не отдаёт «просрочено», и добавлять его ради подписи в чате не нужно — форматтер уже получает `deadline` и `completed_by`. Правило «срок в прошлом **и** пользователь его не сдал» живёт в `bot/formatting.py`, а «сегодня» инъектируется параметром `today` по той же причине, что и в `crud.list_homework` (11.1): иначе тест на границу зависит от календаря. Выполненному заданию ставится только «✅» — «⚠️» и «✅» в одной строке дают противоречивый сигнал.
- **Архив — переключатель, а не второй список в том же сообщении** (Шаг 11.2): активный фильтр кодируется в `callback_data` (`list:archive:<0|1>`), поэтому FSM не нужен и состояние не теряется после перезапуска бота. Склеивать активные и архивные задания в одном экране нельзя: список легко перевалит за лимит Telegram 4096, который форматтер уже вынужден объезжать урезанием.
- **Кнопка архива остаётся на пустом списке актуальных** (Шаг 11.2): иначе в группе, где все задания старше 7 дней, `/list` показал бы «заданий нет» без единой кнопки и архив стал бы недоступен из чата. Текст в этом случае меняется на «Актуальных заданий нет.», а пустой архив остаётся «Заданий пока нет.». При `show_archive_toggle=False` (значение по умолчанию) поведение форматтера прежнее — это закреплено тестом.
- **`include_archived` передаётся в API всегда явно** (Шаг 11.2): при `False` флаг тоже уходит (`include_archived=false`), чтобы поведение списка не зависело от значения по умолчанию на другой стороне. Тест фиксирует payload для обоих значений, а не только для `True`.
- **`/search` без аргументов — это FSM, а не «следующий текст — запрос»** (Шаг 11.2): свободный текст вне FSM — новое домашнее задание, поэтому поиск обязан занять состояние (`SearchStates.waiting_for_query`), иначе «параграф 12» ушёл бы в LLM как ДЗ. Проверка группы (`get_my_group`) стоит ДО перехода в состояние: пользователь без группы должен получить онбординг, а не 404 после ввода запроса. Введённые одни пробелы ожидание не сбрасывают — человек просто нажал Enter.


- **Вложения к черновику живут в FSM, а не в ответе бэкенда** (Шаг 12.2): черновик по правилу 9.2 ничего не пишет в БД, а `Attachment.homework_item_id` not null, поэтому до подтверждения файлам негде быть, кроме состояния бота. Список `{telegram_file_id, file_type}` лежит в `attachments` вместе с черновиком, переживает раунд уточнения (`_start_draft` получает его из FSM) и уходит одним пакетом в `POST /homework`. Как только состояние сброшено (отмена, `/start`, перезапуск бота на `MemoryStorage`), файлы теряются — это осознанная цена за read-only черновик.
- **Подпись к медиа — это текст задания** (Шаг 12.2): отдельный шаг «сначала текст, потом файл» для нового задания был бы лишним, поэтому фото/документ с подписью сразу создаёт черновик (`raw_text=caption`), а файл без подписи даёт просьбу её добавить (и подсказку про второй путь). Подпись-команда (`/list` с фото) заданием не считается — она ничего не описывает.
- **Лимиты вложений проверяет бот до отправки** (Шаг 12.2): бэкенд отклоняет 6 вложений или неизвестный тип целиком (422), то есть из-за лишнего файла пользователь потерял бы всё задание. `MAX_ATTACHMENTS = 5` и `MAX_ATTACHMENT_SIZE = 20 МБ` проверяются в хендлере, отказ касается только файла, а черновик остаётся подтверждаемым. 20 МБ — предел Bot API на скачивание файла ботом: больший файл всё равно не отправить обратно.
- **У фото берётся `message.photo[-1]`** (Шаг 12.2): Telegram отдаёт превью по возрастанию размера, а `file_id` миниатюры ведёт на миниатюру — отправив его обратно, бот показал бы картинку в 90 px вместо оригинала.
- **`files:<id>` перечитывает задание, а не несёт `file_id` в кнопке** (Шаг 12.2): `callback_data` ограничена 64 байтами, а `telegram_file_id` — 60–80 символов, поэтому id файлов в кнопку не помещаются. Один `GET /homework/{id}` (12.1) отдаёт актуальные вложения своей группы, а `None`/пустой список превращаются в алерт «Вложения не найдены».
- **Метка «📎N» — вычисляемое свойство ответа** (Шаг 12.2): как просрочка (11.2), она считается из `attachments` в тексте форматтера, а не хранится в БД. Кнопка «📎 Файлы (N)» стоит вторым столбцом в ряду отметки: отдельный ряд удвоил бы высоту списка и развёл бы кнопки соседних заданий.
- **Отклонённый файл не сбрасывает черновик** (Шаг 12.2): 6-е вложение, файл > 20 МБ и файл в состоянии без черновика только получают ответ-объяснение, а `confirming` и данные состояния остаются на месте — иначе пользователь терял бы уже разобранное задание из-за одного лишнего фото (то же правило, что у лимита раундов уточнения в 9.4).
- **Режим расписания читается из статуса группы перед каждой перерисовкой** (Шаг 13.3): `_render_current_schedule` делает `get_my_group`, а не берёт `schedule_mode` из FSM. Снимок в состоянии нужен только для ветвления при добавлении («спрашивать ли тип недели»); при показе расписания он мог бы разъехаться с БД — режим переключается другим владельцем или с другого устройства, а `/schedule` обязан показывать то, что действует сейчас. Дополнительный HTTP-запрос дешевле, чем шапка «2 недели» у группы, которая уже вернулась к одной неделе.
- **Выбор чётности и типа недели — две клавиатуры, а не одна «умная»** (Шаг 13.3): `schedule_parity_keyboard()` (1️⃣/2️⃣) и `schedule_week_type_keyboard()` (каждую неделю / только нечётная / только чётная) несут разные `callback_data` (`sched_parity:*` и `sched_wtype:*`) и обслуживаются разными хендлерами. Объединение кодировало бы в одном префиксе два разных смысла — «какая неделя сейчас у группы» и «на какой неделе проходит предмет» — и показывало бы пользователю нерелевантные варианты. Кнопка «❌ Отмена» у обеих общая (`sched_add:cancel`).

### Исторические заметки

- **Сущности «староста по секретному коду» в коде нет** (появилась в Шаге 6 и была убрана: роль владельца заменила флаг). Файла `test_starosta_claim.py` нет ни в рабочем дереве, ни в истории git — проверялось в Шаге 7, удалять было нечего.
- **`get_or_create_user(…, group, …)` устарел в Шаге 6**: заменён на `get_or_create_bare_user` + явное управление членством в `join_group_by_code` (раньше функция молча обновляла `full_name`/`group_id` существующего пользователя).

## Технический долг

Заметки «на будущее» / «не критично сейчас». Правило ведения: любая такая
заметка из отчёта по шагу попадает сюда явно, с пометкой когда возвращаться, —
а не остаётся только в тексте ответа. Столбец «когда» указывает шаг или условие.

| Что | Когда вернуться | Почему отложено сейчас |
|---|---|---|
| ~~`GET /homework` отвечает 404; бот должен перехватить и показать дружелюбное «вы ещё не в группе» вместо технического `detail`~~ | Закрыто в Шаге 8.3 | Хендлер `/list` показывает «Вы ещё не в группе.» + онбординг-клавиатуру |
| ~~`close_client()` нужно подключить к остановке polling в `bot/main.py` (сейчас не вызывается)~~ | Закрыто в Шаге 8.4в | В `finally` вызываются `api_client.close_client()` и `bot.session.close()` |
| ~~`needs_clarification` / `clarification_question` не персистятся (на `GET` всегда `false`/`null`)~~ | Закрыто в Шаге 9.2 — персистить больше не нужно | В БД попадают только ПОДТВЕРЖДЁННЫЕ задания, а уточнения живут в ответе `POST /homework/draft`; хранить их в строке задания незачем, Alembic-миграция не нужна |
| ~~Нет уточняющего диалога: при `needs_clarification` бот только просит переписать задание, а запись без предмета остаётся висеть в списке~~ | Закрыто в Шаге 9.3 | Бэкенд (9.2) принимает `clarifications` и ничего не пишет; бот (9.3) показывает черновик, спрашивает уточнение текстом и сохраняет только подтверждённое |
| ~~Бот сломан на `POST /homework`~~ | Закрыто в Шаге 9.3 | Бот переведён на `draft_homework` → `save_homework`; старый `post_homework` удалён |
| ~~`/list` без фильтра по дате: показываются все задания группы, включая просроченные~~ | Закрыто в Шаге 11.2 | Бэкенд (11.1) фильтрует архив по умолчанию, бот (11.2) показывает актуальные, помечает просроченные и открывает архив кнопкой «📦 Показать архив»; поиск — `/search` |
| Поиск (`/search` в боте) отдаёт не больше 20 результатов (лимит бэкенда `search_homework(..., limit=20)`), без постраничности и без подсказки «уточните запрос» | Когда в группе станет заметно больше 20 заданий по одному запросу | Для MVP «лучшие 20 по релевантности» покрывают потребность; бот показывает всё, что вернул бэкенд, своего лимита не добавляет — постраничность отдельная фича |
| Отметка выполнения в архивном виде возвращает список к актуальным: `callback_data` кнопки — `toggle:<id>` и активный фильтр не несёт | Когда понадобится отмечать архивные задания, не выходя из архива | После отметки архивное задание пропадает из вида (оно в архивном списке). Добавить флаг в `callback_data` можно, но это меняет формат кнопок отметки — отдельная правка UX списка |
| Пометка «⚠️ (просрочено)» считается по локальной дате процесса бота, а не по часовому поясу пользователя | Когда бот начнёт обслуживать несколько часовых поясов | `deadline` — дата без времени, бот и бэкенд живут на одной машине, поэтому даты совпадают; распределённому деплою понадобится явная таймзона |
| Морфология и нечёткость в поиске — эвристика (общий префикс 4 символа + триграммы), а не стеммер/лемматизатор | Когда качество поиска начнёт мешать на реальных запросах | Настоящий стеммер (pymorphy) — новая зависимость и словарь на каждый запрос; для школьных формулировок эвристики достаточно, и она одинаково работает на SQLite и Postgres (см. архрешение 11.1) |
| Поиск не учитывает `raw_text` (ищет только по предмету и описанию) | Когда понадобится искать по исходной формулировке пользователя | В списке видно только предмет и описание; поиск по невидимому тексту давал бы «странные» попадания, а служебные слова («до пятницы») — шум |
| `/members` показывает не больше 30 участников (`format_members(..., limit=30)`) и без постраничной навигации — остальные видны только по счётчику «Показаны первые N из M» | Когда группа реально перевалит за 30 человек | Для MVP-групп достаточно; постраничность — отдельная фича, а не правка |
| Переключение политики на `owner_only` не отзывает право публикации у уже допущенных участников (`everyone` выдаёт всем, обратной операции нет) | Отдельный шаг | Обратного массового отзыва в CRUD нет: владелец снимает права вручную кнопками в `/members` |
| `is_duplicate` отдаёт `POST /homework/draft` (вместе с `duplicate_of_id` и `duplicate_description`), а `GET /homework` по-прежнему всегда `false` | Когда появится UI/фича, которой нужен признак дубля в списке | `is_duplicate` — свойство ОТВЕТА на попытку записи, в БД оно не хранится: после 9.2 дубль вообще не создаётся, поэтому и в списке ему взяться неоткуда |
| ~~Нет HTTP-роутера расписания (`ScheduleEntry` есть, CRUD готов)~~ | Закрыто в Шаге 10.1 — эндпоинты `GET/POST /schedule`, `POST /schedule/delete` и `delete_schedule_entry` есть; работа с расписанием из бота и дедлайны — подшаги 10.2–10.3 (состав уточняется) | Ждал своей очереди по правилу «один шаг за раз» |
| ~~Бот не различает срок, подставленный по расписанию: `deadline_from_schedule` в ответе черновика есть, но `format_homework_draft` показывает его как обычную дату («Срок: дд.мм») без пояснения «по расписанию»~~ | Закрыто в Шаге 10.3 | `format_homework_draft` печатает «Срок: дд.мм (по расписанию)», живая проверка подтвердила рендер |
| Бот не напоминает о дедлайнах: срок виден в `/list` и в черновике, но push-уведомлений «завтра сдавать» нет (в Шаге 10 подшаг 10.3 ограничен расписанием и показом срока) | Отдельный шаг / post-MVP | Нужен планировщик и признак «напоминание отправлено» (миграция), а также решение, кому и когда писать; на MVP срок в списке закрывает потребность |
| `/schedule` показывает не больше 30 слотов (`format_schedule(..., limit=30)`) и без постраничной навигации — остальные видны только по счётчику «Показаны первые N из M» | Когда расписание реально перевалит за 30 слотов (≈4+ предмета в каждый из 7 дней) | Для MVP-расписания (недельный шаблон) 30 строк хватает; постраничность — отдельная фича |
| ~~Срок по расписанию учитывает только `weekday`: праздники, каникулы и «чётные/нечётные недели» не моделируются~~ | Чётность закрыта в Шаге 13.1; праздники/каникулы — post-MVP | В 13.1 появились `groups.schedule_mode`, `groups.parity_anchor` и `schedule_entries.week_type`, а `get_next_lesson_date` в biweekly смотрит 14 дней. Календарных исключений (праздники, переносы) по-прежнему нет — это отдельная фича |
| ~~Режим расписания и чётность недели нельзя задать из бота: HTTP-эндпоинт закрыт в Шаге 13.2 (`POST /schedule/mode`), но кнопки в чате нет~~ | Закрыто в Шаге 13.3 | `/schedule` у владельца: «🔁 Режим: 2 недели (чёт/нечёт)» → выбор чётности → `POST /schedule/mode`; «🔄 Сменить чётность недели» и «🔁 Режим: 1 неделя» в режиме `biweekly` |
| ~~Смена режима на `weekly` не предупреждает, что слоты `odd`/`even` перестанут учитываться в дедлайнах (и не предлагает их удалить/перевести в `every`); с 13.2 добавить такой слот в `weekly` уже нельзя (400), но оставшиеся в расписании продолжают показываться~~ | Закрыто в Шаге 13.3 (текстом) | В режиме `weekly` со слотами `odd`/`even` внизу расписания печатается «ℹ️ Пары с пометкой (чёт)/(нечёт) не учитываются в сроках, пока включён режим одной недели.». Конвертация/удаление таких слотов по-прежнему только вручную (кнопкой удаления), автоматического перевода в `every` нет |
| ~~`week_type` не виден в боте: `ScheduleEntryOut` отдаёт его с Шага 13.2, но `format_schedule` показывает только день и предмет, поэтому «физра по чётным» выглядит как обычный слот~~ | Закрыто в Шаге 13.3 | Пометки «(нечёт)»/«(чёт)» в тексте строки и в подписи кнопки удаления; в режиме `biweekly` в шапке режим и чётность идущей недели |
| ~~Предметы не нормализуются: возможны дубли вида «Матан» / «матан»~~ | Закрыто в Шаге 9.1 | `get_or_create_subject` сопоставляет имена без учёта регистра и лишних пробелов, новые — канонизирует (trim + заглавная первая буква) |
| ~~Слияние УЖЕ накопленных в БД дублей предметов («Математический анализ» vs «Математика», «Матан» vs «матан») не делается~~ | Снято уборкой данных (dev-БД очищена) | 9.1 закрывает только нормализацию на входе: существующие строки не переименовываются и не сливаются. Копить их больше негде — dev-БД обнулена; в проде слияние всё ещё понадобится, если дубли успеют накопиться |
| ~~Вложения (фото/документы) не сохраняются~~ | Закрыто в Шаге 12.2 | Бэкенд (12.1) принимает `attachments` и отдаёт их во всех ответах, бот (12.2) прикладывает фото/документы к черновику (подпись = текст задания, файл вдогонку в `confirming`), показывает «Вложения: N шт.», метку «📎N» и кнопку «📎 Файлы (N)» в `/list` и `/search`, отправляя файлы по `file_id` |
| Приложенные к черновику файлы живут только в FSM: при перезапуске бота (`MemoryStorage`), `/start` или отмене черновика список вложений пропадает и задание можно подтвердить без файлов | Когда появится постоянное FSM-хранилище (Redis) или жалобы на потерянные файлы | Хранить вложения до подтверждения больше негде: `Attachment.homework_item_id` not null, а черновик (9.2) в БД не пишет. `MemoryStorage` осознанный выбор MVP; персистентное хранилище — отдельный шаг вместе с настройкой деплоя |
| Убрать уже приложенный файл из черновика нельзя: можно только отменить черновик целиком или подтвердить с лишним файлом | Отдельный шаг, если попросят | В 12.2 нужен был приём файлов, а не управление списком: кнопки «убрать» требуют своей нумерации вложений и отдельного callback-формата |
| Фото/документ в состояниях `waiting_for_clarification`, `SearchStates.waiting_for_query`, `ScheduleStates.waiting_for_subject`, `OnboardingStates.waiting_for_code` не обрабатывается — бот молчит | Когда будет полировка UX (одна общая заглушка для медиа в любом FSM-состоянии) | Так же молча ведут себя все прочие не-текстовые сообщения в FSM и до 12.2; прикрепить файл можно к готовому черновику (`confirming`) или подписью к новому заданию |
| Вложения принимаются по одному сообщению: альбом (media group) из нескольких фото даёт несколько черновиков подряд, а не одно задание с несколькими файлами | Когда появятся жалобы на альбомы | Каждое фото альбома приходит отдельным апдейтом с одинаковой подписью; склейка требует дебаунса по `media_group_id` и таймера — это отдельная фича, а не правка приёма |
| `telegram_file_id` принимается на веру: не проверяются ни `file_unique_id`, ни `mime_type`/размер, ни принадлежность файла приславшему | Когда появится аутентификация API или жалобы на «битые» вложения | API и так без аутентификации (`telegram_user_id` передаётся телом запроса), поэтому проверка владения file_id сама по себе дыру не закрывает; в 12.2 file_id берётся из апдейта Telegram, а не из свободного текста |
| Вложения нельзя добавить к уже сохранённому заданию или удалить из него | Отдельный шаг, если понадобится | 12.1 — только сохранение при создании; редактирование сохранённого задания в MVP не предусмотрено |
| Лимит 5 вложений — константа в коде, в конфиге и БД его нет | Когда понадобится настраивать на инсталляцию | Как и остальные лимиты MVP (`SEARCH_LIMIT`, `ARCHIVED_GRACE_DAYS`), это константа модуля, менять её точечно дешевле, чем заводить настройки |
| `.gitattributes` (LF) добавлен, но правки текстовых файлов на Windows приходят как CRLF — следить за EOL при редактировании | Когда будет время (не привязано к шагу) | Косметика, git нормализует при коммите |
| Имя Docker-тома — `miracle_miracle_pgdata` (проект `miracle` + том `miracle_pgdata`) | Когда будет время (не привязано к шагу) | Косметика, читать не мешает |
| Локальный venv — Python 3.13.12, в `AGENTS.md` целевой 3.12 | Когда будет время / при настройке CI | Код совместим с обеими версиями |
| Нет интеграционного теста полного pipeline с реальным LLM (всё мокано) | Когда будет время (нужен ключ/лимиты) | Тесты не должны ходить в сеть |
| ~~Транспортные ошибки LLM не обрабатываются: ретрай ждёт только `APIError` 503/429, поэтому обрыв соединения с Gemini (`RemoteProtocolError`, поймано живым чеком 13.2) не повторяется и не превращается в `LLMUnavailableError`; в API нет и маппинга `LLMUnavailableError` → 503, всё уходит как 500~~ | Закрыто в Шаге 14.1 | `_is_transient_error` ретраит `httpx.TransportError` (RemoteProtocolError/ConnectError/ReadTimeout), исчерпанные попытки дают `LLMUnavailableError`, а `POST /homework/draft` маппит их в 503/502 |
| Модель проекта по умолчанию `gemini-3.1-flash-lite` иногда отдаёт `503 UNAVAILABLE: This model is currently experiencing high demand` (поймано смоуком 14.1: два прогона подряд, через несколько минут само прошло) | Если 503 начнут повторяться в реальной работе бота | Код корректно отвечает 503 после 3 попыток, так что пользователь видит «сервис временно недоступен», а не 500; переезд на другую модель меняет качество разбора ДЗ — это отдельное решение, а не побочный эффект шага |
| Старый формат `.xls` не читается (`extract_text_from_table` знает только `.csv`/`.xlsx`) — пользователь получит отказ и просьбу пересохранить файл | Когда начнут присылать `.xls` (Excel 97–2003) | `.xls` — бинарный формат, и его разбор без зависимости (`xlrd`) уже не обойтись; `openpyxl`/`xlrd` в проекте сознательно нет |
| XLSX-читатель не разворачивает объединённые ячейки, не разбирает стили и даёт даты числами (Excel-сериал); формулы берутся по кэшированному `<v>` | Когда расписание начнут присылать с объединёнными ячейками «день на две строки» или с датами | Для расписания хватает строк (день/предмет/неделя); объединённая ячейка — вопрос UX показа ошибки, а не формата |
| Импорт расписания пока только в llm-слое: HTTP-эндпоинта нет (`parse_schedule_text`/`parse_schedule_image`/`extract_text_from_table` не вызываются из роутеров) | Шаг 14.2 (API импорта) и 14.3 (бот) | По плану 14 разбит на три подшага; 14.1 — только распознавание |
| Права проверяются в роутере, а не в сервисном слое | Когда будет время (при выделении сервисного слоя) | CRUD сознательно оставлен «глупым» |

| Осиротевшая группа после выхода владельца (нет передачи владения/каскада) | Когда будет время / post-MVP | Осознанное упрощение MVP |
| `SAWarning` про FK-цикл `groups ↔ users` при `drop_all` в тестовой фикстуре | Не трогать, пока вывод тестов не станет реально неудобным | Косметика: `drop_all` падает на цикле FK, но тесты изолированы и проходят |
| `StarletteDeprecationWarning` (`httpx` в `TestClient`) | Когда будет время | Шум от зависимости, на результат не влияет |
| Миграция Шага 6 требует чистой БД (переноса старых строк нет) | При подготовке прод-деплоя | На деве пересоздаём том |
| Нет ограничений длины у `description`/`subject` в `POST /homework` (принимается что угодно, в БД `Text`) | Когда появится аутентификация API / защита от мусора | Через бота недостижимо: описание приходит из ответа Gemini. Прямой вызов API и так может всё — `telegram_user_id` передаётся без проверки, так что лимиты длины сами по себе дыру не закрывают |
| `/start` молча стирает незавершённый черновик (`state.clear()`) | Когда будет время (полировка UX) | Поведение осознанное (команда всегда начинает заново), но пользователю не сообщается, что предпросмотр потерян |

## Текущий статус

- Контейнер `miracle-postgres` (PostgreSQL 15.19) пересоздан с нуля, миграции `4832d721fdac` + `fb9e1642b2b9` применены на чистую БД, `alembic check` — без расхождений; `downgrade -1` → `upgrade head` проходят чисто.
- Live-Postgres smoke (create_group / join / замещение членства / upsert расписания) пройден; констрейнты `uq_groups_invite_code` и `uq_schedule_entries_*` реально ловятся как `IntegrityError`. БД после smoke очищена.
- Красный набор Шага 6 (22 падения) закрыт в Шаге 7: API-слой, схемы и тесты приведены к новой модели.
- `pytest tests -q` → **402 passed** (units: models/schemas/crud/parser/bot_api_client/bot_start_handler/bot_formatting/bot_homework_handler/bot_members_handler/bot_schedule_handler/bot_main/bot_errors_handler; integration: homework, groups, schedule — включая жизненный цикл группы: создать → join → права → policy → leave → состав участников и режимы расписания). Тесты бота не ходят в сеть: Telegram — `FakeSession`, бэкенд — мок `bot.api_client`.
- Шаг 8.4а закрыт: `GET /groups/members` (состав группы для владельца) + 7 тестов; бот не тронут, схема БД не менялась.
- Шаг 8.4б закрыт: `/members` в боте + управление правами и политикой + 19 тестов; бэкенд не тронут, схема БД не менялась.
- Шаг 8.4в закрыт: сборка бота (меню команд, `ping_backend` на старте, graceful shutdown, глобальный обработчик ошибок) + 10 тестов и README; закрыты три пункта техдолга (см. таблицу).
- Шаг 9.1 закрыт: предмет больше не сужается до вузовской специализации (промпт) и сопоставляется без учёта регистра/пробелов (`get_or_create_subject`) + 5 тестов; живой smoke на Gemini и на Postgres пройден. Схема БД и бот не тронуты, миграций нет.
- Шаг 9.2 закрыт: `POST /homework/draft` (read-only разбор, в т.ч. с уточнениями) + `POST /homework` (сохранение подтверждённого, без LLM) + 12 тестов и живой чек на Postgres. Заодно исправлена регрессия 9.1 на новых предметах. Схема БД не менялась, миграций нет. **Бот ждёт 9.3** — на старом payload он получает 422.
- Шаг 9.3 закрыт: бот переведён на диалог подтверждения (черновик → «✅ Всё верно» / «🔄 Уточнить» / «❌ Отменить») + 25 тестов; живая проверка нашла и тут же закрыла пробел 9.2 — черновик теперь отдаёт `duplicate_of_id`, поэтому подтверждение дубликата возвращает существующую запись. Бот перезапущен и опрашивает Telegram. Схема БД не менялась, миграций нет.
- Dev-БД очищена (данные тестовых прогонов): `TRUNCATE ... RESTART IDENTITY CASCADE` по 7 прикладным таблицам, `alembic_version` не тронут — `alembic current` → `fb9e1642b2b9 (head)`, `alembic check` → «No new upgrade operations detected», все счётчики 0, последовательности сброшены. Это закрывает запланированную уборку данных (housekeeping-коммит `60ef415`): копить дубли предметов больше негде.
- Шаг 9.4 закрыт: кнопки подтверждения привязаны к сообщению-предпросмотру (`draft_message_id` в FSM), число раундов уточнения ограничено (`MAX_CLARIFICATION_ROUNDS = 5`) + 4 теста; закрыты две находки живой проверки 9.3. Бэкенд, схема БД и миграции не тронуты — правки только в боте и тестовой заглушке.
- Шаг 10.1 закрыт: HTTP-роутер расписания (`GET /schedule`, `POST /schedule`, `POST /schedule/delete`) + `delete_schedule_entry` + 12 тестов и живой чек на Postgres (БД после него пуста, `alembic check` чист). `models.py`, миграции и бот не тронуты — миграций нет.
- Шаг 10.2 закрыт: `crud.get_next_lesson_date` + `HomeworkDraftOut.deadline_from_schedule` — черновик ДЗ сам подставляет дату ближайшего занятия, если пользователь срок не назвал, + 10 тестов и живой чек на Postgres с реальным Gemini (оба ответа: `2026-11-17`/`true` и `2026-11-15`/`false`). Бот, `models.py` и миграции не тронуты — миграций нет.
- Шаг 10.3 закрыт: расписание в боте (`/schedule`, удаление кнопками, добавление через выбор дня + текст) и пометка «Срок: дд.мм (по расписанию)» в предпросмотре черновика + 28 тестов и живая проверка клиентского кода бота против реального бэкенда (расписание, автоделайн, 403 участнику, 404 на повторное удаление, 400 на пустое имя). Бэкенд, `models.py` и миграции не тронуты — миграций нет.
- Шаг 11.1 закрыт: `GET /homework?include_archived=` (по умолчанию просрочка > 7 дней скрыта, без срока — всегда актуально) и `GET /homework/search` (предмет + описание всех заданий группы, включая архивные; словоформы по общей основе, опечатки по триграммам, порядок «релевантность → свежесть», пустой `q` → 400) + 16 тестов и живой чек на Postgres (2 задания по умолчанию, 3 с архивом, точное слово/предмет/падеж/опечатка находятся, БД после проверки пуста). `models.py`, бот и миграции не тронуты — миграций нет; бот получит переключатель архива и поиск в 11.2.
- Шаг 11.2 закрыт: бот показывает просроченные задания («⚠️ (просрочено)» только невыполненным), `/list` открывает архив кнопкой «📦 Показать архив» / «📋 Только актуальные», появилась команда `/search` (с аргументом — сразу, без аргумента — запрос текстом через FSM) + 27 тестов и живая проверка клиентского кода бота против реального бэкенда (актуальный список с пометкой, архив из двух заданий, поиск по опечатке «праграф 12», 400 на пустой запрос, 404/None без группы). Бэкенд, `models.py` и миграции не тронуты — миграций нет; БД после проверки очищена, бот перезапущен.
- Шаг 12.1 закрыт: вложения к заданиям на бэкенде — `POST /homework` принимает `attachments` (photo/document, до 5), `attachments` есть в ответах confirm, `GET /homework`, `GET /homework/search`, а новый `GET /homework/{homework_id}` отдаёт одно задание со вложениями (нужен боту в 12.2) + 18 тестов и живой чек на Postgres (22 проверки, БД после проверки пуста). `models.py`, миграции и бот не тронуты — миграций нет.
- Шаг 12.2 закрыт: вложения в боте — приём фото/документов (подпись = текст задания, файл вдогонку к черновику в `confirming`, лимит 5 файлов и 20 МБ, отказ не сбрасывает черновик), «Вложения: N шт.» в предпросмотре, метка «📎N» и кнопка «📎 Файлы (N)» (`files:<id>`) в `/list` и `/search`, отправка файлов по `file_id` через `get_homework` + 22 теста и живая проверка клиентского кода бота против реального бэкенда (черновик с 2 вложениями, рендер списка, `get_homework`, поиск; БД после проверки пуста, бот перезапущен). Бэкенд, `models.py` и миграции не тронуты — миграций нет.
- Шаг 13.1 закрыт: режимы расписания и чётность недель на уровне БД и CRUD — `groups.schedule_mode`/`parity_anchor`, `schedule_entries.week_type` (уникальность расширена до `group/weekday/subject/week_type`), миграция `6eced0f92b82`, `get_week_parity`, `set_group_schedule_mode`, `upsert_schedule_entry(..., week_type=...)`, порядок `weekday → week_type → id` и `get_next_lesson_date` с горизонтом 14 дней в biweekly + 16 тестов и живой чек на Postgres (`upgrade head` → `downgrade -1` с дублями слотов → `upgrade head`, `alembic check` чист, 20 утверждений смоука и проверка схемы после `downgrade`, БД после проверки очищена). Роутеры, схемы API, бот и `formatting` не тронуты — HTTP-слой (13.2) и бот (13.3) впереди.
- Шаг 13.2 закрыт: `week_type` в `POST /schedule`/`GET /schedule` (в режиме `weekly` слоты `odd`/`even` → 400), `POST /schedule/mode` (только владелец; `biweekly` без чётности → 400) и `schedule_mode`/`current_week_parity` в `GroupStatusOut` + 9 тестов и живой чек на Postgres (21 проверка, включая автодедлайн по `even`-слоту на следующую неделю; БД после проверки пуста, `alembic check` чист). Бот, `models.py` и миграции не тронуты — миграций нет; бот получит режим и пометку чётности в 13.3.
- Шаг 13.3 закрыт: режим, чётность и типы недель в боте — `add_schedule_entry(..., week_type=...)`, `set_schedule_mode`, шапка «📅 Режим: 2 недели (сейчас нечётная)», пометки «(нечёт)»/«(чёт)» в тексте и кнопках, пояснение о неучаствующих в сроках парах при `weekly`, кнопки «🔁 Режим: 2 недели (чёт/нечёт)» / «🔄 Сменить чётность недели» / «🔁 Режим: 1 неделя» и отдельный шаг выбора типа недели при добавлении слота + 25 тестов и живая проверка клиентского кода бота против реального бэкенда с реальным Gemini (31 проверка: шапка и пометки, автодедлайн по `even`-слоту на следующую чётную неделю `2026-11-24` с «(по расписанию)», 403 участнику, `weekly` с подсказкой и 400 на `odd`; БД после проверки пуста, бот перезапущен). Бэкенд, `models.py` и миграции не тронуты — миграций нет.
- Шаг 14.1 закрыт: распознавание расписания из текста/таблиц/фото и устойчивость LLM — ретрай `httpx.TransportError` (RemoteProtocolError/ConnectError/ReadTimeout), `ParsedScheduleSlot`/`ParsedSchedule`, `parse_schedule_text`, `parse_schedule_image` (байты + mime_type через `types.Part.from_bytes`), `extract_text_from_table` (CSV utf-8-sig/cp1251 и XLSX на `zipfile` + `xml.etree` без внешних зависимостей), кодовая нормализация слотов (канонизация предмета, `weekly` → `every`, дубликаты) и маппинг `LLMUnavailableError` → 503 / `LLMParsingError` → 502 в `POST /homework/draft` + 24 теста и живой smoke на Gemini (`gemini-3.5-flash-lite`: текст в двух режимах, CSV и XLSX; дефолтная `gemini-3.1-flash-lite` в момент проверки отдавала 503 — это корректно стало `LLMUnavailableError`). Бот, `models.py` и миграции не тронуты — миграций нет.
- `pytest tests -q` → **426 passed** (11.1: +10 unit `test_crud`, +6 integration `test_homework_api`; 11.2: +3 unit `test_bot_api_client`, +14 `test_bot_formatting`, +10 `test_bot_homework_handler`; 12.1: +3 unit `test_crud`, +7 новый `test_schemas`, +8 integration `test_homework_api`; 12.2: +5 unit `test_bot_api_client`, +5 `test_bot_formatting`, +12 `test_bot_homework_handler`; 13.1: +1 unit `test_models`, +15 unit `test_crud`; 13.2: +8 integration `test_schedule_api`, +1 integration `test_homework_api`; 13.3: +4 unit `test_bot_api_client`, +12 `test_bot_formatting`, +9 `test_bot_schedule_handler`; 14.1: +20 unit `test_parser`, +4 integration `test_homework_api`; срок в `PARSED` относительный, тест сортировки запрашивает `include_archived=True`).
- Версии: SQLAlchemy 2.1.0, Alembic 1.20.0, google-genai 2.25.0, tenacity 9.1.4.

## Что дальше (предложение)

0. **Шаг 8 закрыт** (8.1–8.4в, см. выше): бот собран целиком — онбординг, приём ДЗ,
   список, управление группой, меню команд, обработка ошибок и остановка.
   Живой smoke на реальном боте не делался (нет токена/сети в тестах) — если нужно,
   это отдельный шаг.
1. ~~**Эндпоинты расписания** (`ScheduleEntry` в модели есть, CRUD `upsert_schedule_entry`/
   `list_schedule` готовы, HTTP-роутера пока нет).~~
   **Бэкенд закрыт в Шаге 10.1** (`GET/POST /schedule`, `POST /schedule/delete`,
   `delete_schedule_entry`), **автоделайн по расписанию — в Шаге 10.2**
   (`crud.get_next_lesson_date` + `deadline_from_schedule`), **бот — в Шаге 10.3**
   (`/schedule`, управление слотами из чата, пометка «(по расписанию)»).
   Остались **напоминания о дедлайнах** (push «завтра сдавать») — отдельный шаг:
   нужен планировщик и миграция под признак «напоминание отправлено».
2. ~~**Персистенция `needs_clarification`/`clarification_question`** — новая Alembic-миграция, чтобы `GET /homework` отдавал реальные значения.~~
   **Снято в Шаге 9.2**: персистить нечего — в БД попадают только подтверждённые задания,
   а флаги уточнения живут в ответе `POST /homework/draft`.
3. ~~**Сопоставление предметов** с существующими в группе (нормализация, не плодить дубли).~~
   **Закрыто в Шаге 9.1** для новых заданий (регистронезависимое сопоставление + канонизация).
   Осталось слияние уже накопленных дублей — это уборка данных, а не код (dev-БД уже очищена).
4. ~~**Уточняющий диалог** при `needs_clarification=True`.~~
   **Закрыто**: бэкенд в Шаге 9.2 (`POST /homework/draft` принимает `clarifications`, в БД не
   пишет), бот в Шаге 9.3 (предпросмотр, «🔄 Уточнить», «✅ Всё верно», «❌ Отменить»);
   устойчивость диалога (старые кнопки, предел раундов) — Шаг 9.4.
5. ~~**Вложения** (фото/документы) — сохранение Telegram file_id.~~
   **Закрыто**: бэкенд в Шаге 12.1 (`attachments` в `POST /homework` и во всех
   ответах с заданиями, `GET /homework/{homework_id}` отдаёт одно задание со
   вложениями), бот в Шаге 12.2 (приём фото/документов подписью и вдогонку к
   черновику, счётчик в предпросмотре, метка «📎N» и кнопка «📎 Файлы (N)» в
   `/list` и `/search`, отправка файлов по `file_id`).
   Осталось (см. техдолг): персистентный список вложений черновика, удаление
   файла до подтверждения, альбомы (media group) и обработка медиа в FSM-состояниях.
6. **Интеграционные тесты** полного pipeline создания ДЗ (сейчас LLM замокан).
7. ~~**Шаг 11 — фильтрация и поиск по заданиям**: бэкенд закрыт в 11.1
   (`include_archived`, `GET /homework/search` с словоформами и опечатками);
   осталось **бот (11.2)** — переключатель «актуальные / архив» в `/list`
   и поиск заданий из чата (пометка просроченных — там же).~~
   **Закрыто в Шаге 11.2**: `/list` помечает просроченные и переключает архив
   кнопкой, `/search` ищет с аргументом или спрашивает запрос текстом.

8. **Режимы расписания и чётность недель (Шаг 13)** — **закрыт целиком**:
   13.1 (БД, миграция, CRUD), 13.2 (`week_type` в `POST /schedule` и
   `ScheduleEntryOut`, `POST /schedule/mode`, режим и чётность идущей недели в
   `GroupStatusOut`), 13.3 (бот: шапка режима и текущей недели, пометки
   «(нечёт)»/«(чёт)» в тексте и кнопках, выбор типа недели при добавлении слота,
   кнопки переключения режима, пояснение «почему у предмета пропал срок»).
   Осталось post-MVP: календарные исключения (праздники, переносы) — их в модели
   по-прежнему нет.

9. **Шаг 14 — распознавание и импорт расписания** (текст, таблицы CSV/XLSX, фото),
   личные расписания участников и устойчивость LLM. **14.1 закрыт**: LLM-парсер
   расписания (`parse_schedule_text`, `parse_schedule_image`), программное чтение
   таблиц (`extract_text_from_table`), кодовая нормализация слотов и ретрай сетевых
   обрывов с маппингом ошибок LLM в 503/502.
   Осталось: **14.2** — личные/общие расписания и HTTP-API импорта, **14.3** — бот
   (команда импорта, загрузка файла и фото, показ результата и подтверждение).

> Пункты 1–6 — предложение по декомпозиции; порядок и состав уточняются перед реализацией (правило «один шаг за раз»).
