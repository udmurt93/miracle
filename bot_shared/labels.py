"""Канонические подписи кнопок обоих ботов.

Источник — `docs/BOT_UX.md`, раздел 13.1 («Названия разделов и действий»),
плюс подписи области расписания из раздела 6.2 и подтверждений из 13.2.
Эмодзи — часть стабильной подписи: менять их нельзя.

Никаких aiogram/VK-импортов здесь нет: это чистые строки.
"""

# --- Главное меню: ровно 4 раздела в одинаковом порядке (раздел 4.1) ---
BTN_HOMEWORK = "📋 Задания"
BTN_SCHEDULE = "📅 Расписание"
BTN_SEARCH = "🔍 Поиск"
BTN_GROUP = "👥 Группа"

# --- Навигация и общие действия ---
BTN_BACK = "◀️ Назад"
BTN_CANCEL = "❌ Отмена"
BTN_CONFIRM = "✅ Подтвердить"
BTN_APPLY = "✅ Применить"
BTN_CLARIFY = "🔄 Уточнить"
BTN_ADD = "➕ Добавить"
BTN_EDIT = "✏️ Изменить"
BTN_EDIT_MANUAL = "✏️ Заполнить вручную"
BTN_DELETE = "🗑 Удалить"
BTN_DELETE_CONFIRM = "✅ Удалить"
BTN_ADD_CONFIRM = "✅ Добавить"
BTN_FILES = "📎 Файлы"
BTN_ADD_FILE = "➕ Добавить файл"
# Дубликат при добавлении: primary «Не добавлять», secondary «Добавить всё равно»
# (docs/BOT_UX.md, раздел 7.3).
BTN_DUPLICATE_SKIP = "Не добавлять"
BTN_DUPLICATE_FORCE = "Добавить всё равно"

# --- Группа ---
BTN_MEMBERS = "👥 Участники"
BTN_QR = "📱 QR-код"
BTN_NOTIFICATIONS = "🔔 Уведомления"
BTN_SETTINGS = "⚙️ Настройки"
BTN_LEAVE_GROUP = "🚪 Выйти из группы"

# --- Задания ---
BTN_ARCHIVE = "🗄 Архив"
BTN_ACTUAL = "📋 Актуальные"
BTN_SORT = "🔄 Сортировка"
BTN_MARK_DONE = "✅ Отметить выполненным"
BTN_UNMARK = "↩️ Снять отметку"
BTN_OPEN_HOMEWORK = "📋 Открыть задания"
BTN_OPEN = "📋 Открыть"

# Ручное заполнение нового ДЗ (раздел 7.3, fallback при недоступной LLM).
BTN_MANUAL_SUBJECT = "📚 Предмет"
BTN_MANUAL_DESCRIPTION = "📝 Описание"
BTN_MANUAL_DEADLINE = "📅 Срок"
BTN_MANUAL_NO_DEADLINE = "🚫 Без срока"

# --- Расписание ---
BTN_SETUP = "⚙️ Настроить"
BTN_EDIT_LESSONS = "✏️ Править пары"
BTN_ADD_LESSON = "➕ Добавить пару"
BTN_FILL_DAY = "✍️ Заполнить день текстом"
BTN_IMPORT = "📥 Импорт"
BTN_RECOGNIZE = "🤖 Распознать"
BTN_COPY_FROM_GROUP = "📋 Скопировать из группы"
BTN_CREATE_OWN = "✏️ Создать своё"
BTN_RESET = "🗑 Сбросить"
BTN_APPEND = "➕ Дополнить"
BTN_REPLACE_ALL = "♻️ Заменить целиком"
BTN_IMPORT_SAVE = "✅ Сохранить расписание"
BTN_DISCARD_CONFIRM = "Да, отбросить"

# Режим недели и чётность (раздел 6.2, Action catalog).
BTN_MODE_PARITY = "🔄 Режим/чётность"
BTN_MODE_WEEKLY = "Одна неделя"
BTN_MODE_BIWEEKLY = "Две недели"
BTN_PARITY_ODD = "Нечётная"
BTN_PARITY_EVEN = "Чётная"

# Область расписания: group / personal (раздел 6.2).
BTN_SCOPE_GROUP = "👥 Общее"
BTN_SCOPE_PERSONAL = "👤 Личное"

# --- Поиск ---
BTN_FIND = "Найти"
BTN_NEW_SEARCH = "🔍 Новый запрос"

# --- Уведомления ---
BTN_ENTER_MANUALLY = "✏️ Ввести вручную"

# --- Онбординг ---
BTN_CREATE_GROUP = "Создать группу"
BTN_JOIN_BY_CODE = "Войти по коду"
BTN_JOIN = "Войти"

# --- Подтверждения опасных действий (раздел 13.2) ---
BTN_YES_DELETE = "Да, удалить"
BTN_YES_LEAVE = "Да, выйти"
BTN_YES_RESET = "Да, сбросить"
BTN_YES_REPLACE = "Да, заменить"
