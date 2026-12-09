# Miracle — прогресс проекта

Трекер домашних заданий: Telegram-бот + FastAPI-бэкенд + PostgreSQL + Mini App.
Владелец группы пишет ДЗ свободным текстом, LLM структурирует, участники видят
список, расписание, вложения и напоминания.

## Текущее состояние

- **Шаг 27.5 закрыт.** Строгий офлайн-аудит VK-интеграции (27.1–27.4) и
  исправление найденных ошибок: Mini App берёт отметку выполнения из
  `HomeworkOut.completed`, а не только из `completed_by` (там лишь Telegram
  id, поэтому VK-пользователь не видел свои отметки); после выхода из группы
  или отмены VK-бот снимает inline-клавиатуру подтверждения. Подпись launch
  params закреплена регрессионными тестами: подписывается URL-encoded строка
  отсортированных `vk_`-параметров, пустые значения вроде
  `vk_access_token_settings=` входят в расчёт, а запятые и не-ASCII символы
  кодируются (`friends%2Cnotify`). Остальные проверенные зоны (лимиты
  клавиатур и текста, `sendMessageEventAnswer`, загрузка вложений, миграция
  `e8b2c4d6a901`, JWT/legacy-контракт, iframe-заголовки, SIGTERM-остановка) —
  без изменений.
- **Шаг 27.4 закрыт.** VK-бот достиг паритета с Telegram. Новые модули:
  `vk_bot/media.py` (разбор фото/документов из `message_new`, лимит размера,
  скачивание и обратная загрузка: фото с фолбэком в документ),
  `vk_bot/scheduler.py` (фоновая рассылка сводок: `GET /notifications/due?platform=vk`,
  `messages.send`, отметка `mark_notification_sent`, устойчивость к сетевым
  ошибкам и `901`). Задания: список (4 на страницу, архив/область, поиск),
  карточка с отметкой/снятием выполнения, скачивание вложений, правка
  (предмет/текст/срок/файлы), удаление с подтверждением, добавление через FSM
  (группа/личное, предмет из расписания или вручную, автодедлайн от пары или
  ручная дата, несколько фото/документов) с проверкой права публикации.
  Расписание: сегодня/завтра/неделя, области `group`/`personal`/`effective`,
  паритет недель, детали пар и мультифайловый AI-импорт
  (`draft` → предпросмотр → `append`/`replace`). Уведомления: включение,
  дни, время, часовой пояс, включение просрочки — всё inline-кнопками.
  `vk_bot/main.py` поднимает планировщик рядом с Long Poll и гасит его по
  SIGTERM. Инфраструктура Шага 27.3 (свой клиент `vk_api`, Long Poll, FSM,
  JSON-клавиатуры, онбординг, `/join`, карточка группы, QR, права, выход,
  третий процесс в `entrypoint`) сохранена.
- **Тесты:** `pytest tests -q` → **1193 passed**, строго офлайн (без Telegram,
  VK и Gemini).
- **Alembic head:** `e8b2c4d6a901` (Шаг 27.1).
- **Стек:** Python 3.12, FastAPI, SQLAlchemy 2.0 (sync), Alembic, PostgreSQL 15 +
  psycopg 3, aiogram 3, google-genai + резервный OpenAI-совместимый провайдер,
  pytest. Mini App — ванильный ES-модульный JS без сборки.
- **Запуск:** `docker compose up -d` → `alembic upgrade head` →
  `uvicorn backend.app.main:app` → `python -m bot.main` и (при заданных
  `VK_BOT_TOKEN`/`VK_GROUP_ID`) `python -m vk_bot.main`. Подробно — `README.md`.
  История решений — git log (`Step N: ...`).

## Карта проекта

| Путь | Назначение |
|---|---|
| `backend/app/models.py` | Group, User, Subject, HomeworkItem, Attachment, Completion, ScheduleEntry, NotificationSettings |
| `backend/app/crud.py` | работа с БД; `flush()` в CRUD, `commit()` в роутере |
| `backend/app/schemas.py` | Pydantic-схемы HTTP API |
| `backend/app/auth.py` | initData/launch params → JWT, Bearer-dependency, согласование id (Telegram/VK) |
| `backend/app/notifications.py` | местное время, окно срабатывания, сборка сводок |
| `backend/app/storage.py` | вложения: белый список, magic bytes, save/read/delete; `local` или `s3` |
| `backend/app/s3_client.py` | S3-совместимое хранилище: path-style URL, подпись AWS SigV4 (stdlib + httpx) |
| `backend/app/routers/` | `auth`, `groups`, `homework`, `attachments`, `schedule`, `notifications` |
| `backend/app/llm/client.py` | единственная точка вызова LLM-провайдера |
| `backend/app/llm/parser.py` | ДЗ, дедуп, расписание, CSV/XLSX, мультифайлы |
| `backend/alembic/versions/` | миграции до `e8b2c4d6a901` |
| `bot/api_client.py` | единственный HTTP-клиент ботов (секрет на всех запросах), `platform="vk"` → `vk_user_id` |
| `vk_bot/` | VK-бот: `vk_api`, `longpoll`, `fsm`, `keyboards`, `formatting`, `profiles`, `media`, `scheduler`, `handlers/` |
| `bot/middlewares.py` | синхронизация профиля `first_name`/`username` |
| `bot/formatting.py` | чистые HTML-форматтеры и клавиатуры |
| `bot/handlers/` | `start`, `groups`, `members`, `homework`, `schedule`, `notifications`, `menu`, `errors` |
| `bot/states.py`, `bot/keyboards.py` | FSM-состояния и клавиатуры |
| `bot/scheduler.py` | фоновая рассылка сводок о дедлайнах |
| `frontend/` | Mini App: `index.html`, `css/styles.css`, `js/views/*` |
| `tests/unit/` | логика и бот на заглушках (сеть запрещена) |
| `tests/integration/` | `TestClient` + статика Mini App |
| `entrypoint.py` | запуск контейнера: миграции, uvicorn, healthcheck, Telegram-бот и VK-бот, супервизор |
| `Dockerfile`, `.dockerignore` | образ App для Railway (`python:3.12-slim`, `appuser`) |
| `railway.toml`, `DEPLOY.md` | конфиг деплоя и пошаговая инструкция |

## Ключевые инварианты

- Бэкенд и бот — разные процессы и `Settings`; секреты только в `.env`.
- Все HTTP-вызовы бота — через `bot/api_client.py`; при непустом
  `INTERNAL_API_SECRET` заголовок `X-Internal-Secret` уходит на **все** запросы,
  не только на `/notifications/*`.
- LLM вызывается только из `llm/client.py`; роутеры и бот зовут
  `parse_homework_text` / `check_duplicate` / `parse_schedule_*`.
- Личные ДЗ: `personal_user_id IS NULL` — групповое, иначе только владельцу.
  Чужое личное — 404 везде; групповое правит только участник с правом
  публикации (иначе 403).
- Схема БД меняется только Alembic-миграцией; `alembic check` чистый.
- Расписание: `weekday` 0=Пн…6=Вс, режимы `weekly`/`biweekly`, типы
  `every`/`odd`/`even`, детали пары (`lesson_number`, `lesson_time`, `room`,
  `teacher`) nullable; уникальности слота нет.
- Личное расписание перекрывает общее целиком; плавающий срок считается от
  `created_at`; импорт — `draft` (read-only) → `bulk` (единственная запись).
- Уведомления: местное время через `timezone_offset_minutes`, окно догона
  60 минут, `last_notified_date` защищает от повторной отправки; настройки
  личные и доступны любому участнику.
- Mini App — монохромный стиль, только системный шрифт и inline SVG; данные
  Telegram выводятся через `textContent`, не как HTML.
- Все тесты офлайн; `pytest tests -q` не должен ходить в сеть.
- `DATABASE_URL` нормализуется (`normalize_database_url`): Railway отдаёт
  `postgres://`/`postgresql://`, приложение работает с `postgresql+psycopg://`.
- Вложения: `STORAGE_BACKEND=local` — файлы в `ATTACHMENTS_DIR`, `s3` — ключи
  `<S3_PREFIX>/<group_id>/<uuid><ext>` в бакете; `storage_path` в БД
  интерпретируется по активному backend'у. Отдача — всегда через
  `storage.read_attachment_bytes`, не `FileResponse`.
- `GET /health` проверяет БД (`SELECT 1`): 200 `{"status": "ok"}` или 503
  `{"status": "error", "detail": "database unavailable"}`.
- Один шаг — один коммит; после значимой фичи — минимум один тест.
- `reply_markup=None` не убирает клавиатуру Telegram — нужна `empty_keyboard()`.
- Ошибки LLM: `LLMParsingError` (не разобралось) → 502, `LLMUnavailableError`
  (временный сбой) → 503; транспортные сбои ретраятся.
- `/start` поверх активного FSM сбрасывает состояние и предупреждает об отмене.
- Медиа в текстовых FSM-шагах получает подсказку и **не** сбрасывает состояние.
- Отметка выполнения в архиве перерисовывает архив (callback `toggle:<id>:1:<sort>`),
  старый `toggle:<id>` означает актуальные задания.

## Технический долг (открыто, post-MVP)

- `storage/` без квоты и ротации; бэкап только вместе с диском. Для деплоя
  на Railway используйте `STORAGE_BACKEND=s3` (Railway Bucket): локальный
  диск Free/Trial не гарантирован.
- Поиск: максимум 20 результатов, без постраничности; не смотрит `raw_text`.
- Просрочка считается по локальной дате процесса — при нескольких TZ нужен
  явный пояс.
- Морфология/опечатки — эвристики, не стеммер.
- `/members` — 30 участников без страниц.
- `owner_only` не отзывает право у уже допущенных.
- `is_duplicate` есть только в ответе черновика.
- Вложения черновика живут в FSM (`MemoryStorage`) и теряются при рестарте —
  нужен Redis.
- Альбомы (media group) не склеиваются в одно задание.
- `.xls` не читается: понятный 400 с советом пересохранить в `.xlsx`.
- Импорт: предпросмотр нельзя поправить по слотам; `replace` необратим.
- `downgrade` миграции личных слотов удаляет данные — учесть при прод-деплое.
- Права проверяются в роутере, не в сервисном слое.
- Осиротевшая группа после выхода владельца.
- Миграция Шага 6 требует чистой БД при прод-деплое.
- Нет теста полного pipeline с реальным LLM (нужен ключ/лимиты).
- VK-бот: Long Poll без переподключения при падении сети — процесс
  перезапускает платформа; планировщик сводок живёт в процессе бота и не
  переживает рестарт (отметки — на бэкенде).
- `completed_by` в ответах ДЗ содержит только Telegram id; VK-пометки видны
  через отдельное поле `completed` (для запросившего пользователя).
- `downgrade` VK-миграции упадёт, если в БД есть VK-пользователи без
  `telegram_user_id` — откат требует ручного решения.

## История

| Шаги | Вехи |
|---|---|
| 1–7 | скелет, Docker/Postgres, модели и миграции; LLM-парсер ДЗ и дедуп; API ДЗ; инвайт-коды, владелец, `can_post`, `posting_policy`, расписание |
| 8–14 | бот: онбординг, приём ДЗ, `/list`, `/members`, ошибки; архив и поиск; вложения; `weekly`/`biweekly`; импорт расписания, личное расписание и автодедлайн |
| 15–18 | JWT Bearer и QR; серверное хранилище вложений; реальные CSV/XLSX/фото и диагностика LLM; связка расписания и ДЗ, перепривязка предметов |
| 19–20 | нижнее меню и объединённый экран группы; Telegram Mini App: главная, расписание, группа, настройки, QR, импорт |
| 21 | резервный OpenAI-совместимый LLM-провайдер (NVIDIA NIM), быстрый переход при 503 |
| 22 | полноценное расписание: детали пары, 4 вкладки, чётность, мультифайловый импорт |
| 23 | личные ДЗ и управление заданиями: матрица прав, `PATCH`/`DELETE`, правка в боте и Mini App |
| 24 | гибкие уведомления о дедлайнах: бэкенд, бот-планировщик и экран настроек, Mini App |
| 25 | профиль `first_name`/`username`, `X-Internal-Secret` на всех запросах бота, синхронизация профиля, имена в группе и Mini App, UX-фиксы |
| 26.1 | Railway Bucket/S3 для вложений (SigV4-клиент без boto3), нормализация `DATABASE_URL`, `/health` с проверкой БД |
| 26.2 | контейнер для Railway: `entrypoint.py`, `Dockerfile`, `.dockerignore`, `railway.toml`, `DEPLOY.md` |
| 27.1 | VK-бэкенд: `vk_user_id` и CHECK платформенного id, подпись launch params и `POST /auth/vk`, `vk_user_id` во всех API, фильтр `/notifications/due?platform`, `GET /` → `/app` |
| 27.2 | VK Mini App на общем фронтенде: VK Bridge и автоопределение платформы, `POST /auth/vk`, `#join_`-диплинки и VK-ссылка приглашения, кросс-платформенные имена, `VKWebAppCopyText`/insets, iframe-заголовки без блокировки |
| 27.3 | VK-бот: свой клиент VK API на `httpx`, Groups Long Poll, FSM и JSON-клавиатуры, онбординг/`/join`/группа/QR/права/выход, платформенный `api_client`, третий процесс в `entrypoint` |
| 27.4 | Полный паритет VK-бота: задания (список/карточка/правка/удаление/добавление с вложениями), расписание (день/неделя/области/паритет) и мультифайловый AI-импорт, настройки уведомлений и фоновый планировщик сводок в процессе Long Poll |
| 27.5 | Аудит VK-интеграции: `completed` в Mini App для VK-пользователей, очистка inline-клавиатуры после выхода/отмены, регрессионные тесты URL-encoded подписи и пустых параметров |
| 28.3 | VK-бот: главное меню и разделы, `/start` с фактами группы, `/group` в формате TG, экран `/members` с правами и политикой, единый текст ошибок и подписи кнопок |
| 28.4 | Паритет ДЗ VK с TG: список по сроку с сортировкой и архивом, inline-отметка и файлы в списке, platform-only карточка, одинаковые меню правки/удаления, поиск через общий форматтер, удалён фильтр области |
| 28.5 | Паритет расписания VK с TG: четыре вкладки периода, настройка общей/личной области, добавление/удаление и заполнение дня, копирование и сброс личного, `weekly`/`biweekly` с чётностью, импорт текстом/файлом; тексты из общих форматтеров, реестр xfail пуст |

## Что дальше

1. **Деплой на Railway:** развернуть по `DEPLOY.md`, проверить `/health`,
   `/start`, Mini App, вложения в Railway Bucket и парсинг Gemini на живом
   контуре.
2. **ВКонтакте:** подключить сообщество и Mini App в кабинете VK, задать
   `VK_BOT_TOKEN`/`VK_GROUP_ID`/`VK_APP_ID` и проверить Long Poll, QR и
   мобильный WebView на живом контуре.
3. **Шаг 27.4 закрыт:** задания, расписание и уведомления VK-бота на готовом
   ядре; следующий шаг — живая проверка в сообществе VK.
4. **Post-MVP:** праздники/переносы, Redis для FSM и альбомов, постраничность,
   закрытие legacy-пути API.
