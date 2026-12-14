"""Чистое форматирование сообщений бота для Telegram.

Никаких обращений к бэкенду и Telegram: функции принимают уже полученные
данные и возвращают готовый HTML-текст и клавиатуру. Вынесено отдельно,
чтобы покрывать тестами без запуска aiogram-диспетчера.

Формат ответа бэкенда (`HomeworkOut`): id, subject, description, deadline,
needs_clarification, clarification_question, created_at, completed_by,
is_duplicate, attachments (список `AttachmentOut`: id, telegram_file_id,
file_type). Для состава группы — `MemberOut`: telegram_user_id, full_name,
is_owner, can_post. Для расписания — `ScheduleEntryOut`: id, weekday, subject,
week_type (0 = понедельник … 6 = воскресенье; week_type — every/odd/even).
"""

from __future__ import annotations

import html
from datetime import date, datetime, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot_shared.labels import (
    BTN_ACTUAL,
    BTN_ADD,
    BTN_ADD_FILE,
    BTN_ADD_LESSON,
    BTN_APPLY,
    BTN_ARCHIVE,
    BTN_BACK,
    BTN_CANCEL,
    BTN_CLARIFY,
    BTN_COPY_FROM_GROUP,
    BTN_CREATE_OWN,
    BTN_DELETE,
    BTN_EDIT,
    BTN_EDIT_MANUAL,
    BTN_FILES,
    BTN_FILL_DAY,
    BTN_MANUAL_DEADLINE,
    BTN_MANUAL_DESCRIPTION,
    BTN_MANUAL_NO_DEADLINE,
    BTN_MANUAL_SUBJECT,
    BTN_MARK_DONE,
    BTN_NEW_SEARCH,
    BTN_OPEN,
    BTN_SCOPE_GROUP,
    BTN_SCOPE_PERSONAL,
    BTN_SORT,
    BTN_UNMARK,
    BTN_YES_DELETE,
)
from bot_shared.texts import (
    EMPTY_ACTUAL_LIST_TEXT,
    EMPTY_ARCHIVE_LIST_TEXT,
    EMPTY_FILES_TEXT,
    HOMEWORK_CARD_HEADER,
    HOMEWORK_DELETE_CONFIRM_TEXT,
    HOMEWORK_EDIT_CLARIFICATION_PROMPT_TEXT,
    HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT,
    HOMEWORK_EDIT_NO_CHANGES_TEXT,
    HOMEWORK_EDIT_PREVIEW_HEADER,
    HOMEWORK_EDIT_PROMPT_TEXT,
    HOMEWORK_FILES_HEADER,
    HOMEWORK_FILES_DELETE_HINT,
    HOMEWORK_NO_DEADLINE_TEXT,
    HOMEWORK_NO_SUBJECT_TEXT,
    HOMEWORK_OVERDUE_TEXT,
    HOMEWORK_MANUAL_NO_DESCRIPTION_TEXT,
    HOMEWORK_MANUAL_NO_SUBJECT_TEXT,
    HOMEWORK_MANUAL_PREVIEW_TITLE,
    HOMEWORK_SCOPE_GROUP_TEXT,
    HOMEWORK_SCOPE_PERSONAL_TEXT,
    HOMEWORK_STATUS_DONE_TEXT,
    HOMEWORK_STATUS_PENDING_TEXT,
    SCHEDULE_DAY_FILL_PREVIEW_EMPTY,
    SCHEDULE_DAY_FILL_PREVIEW_TITLE,
    SCHEDULE_DELETE_PAIR_CONFIRM_TEMPLATE,
    SCHEDULE_MODE_BIWEEKLY_LINE_TEMPLATE,
    SCHEDULE_MODE_MENU_TEMPLATE,
    SCHEDULE_MODE_WEEKLY_LINE,
    SCHEDULE_NO_LESSONS_TEXT,
    SCHEDULE_NO_PARITY_LESSONS_TEXT,
    SCHEDULE_NOT_CONFIGURED_TEXT,
    SCHEDULE_PARITY_CURRENT_TEMPLATE,
    SCHEDULE_PARITY_EVEN_TEXT,
    SCHEDULE_PARITY_ODD_TEXT,
    SCHEDULE_PARITY_PROMPT_TEXT,
    SCHEDULE_SCOPE_GROUP_LABEL,
    SCHEDULE_SCOPE_LINE_TEMPLATE,
    SCHEDULE_SCOPE_PERSONAL_LABEL,
    SCHEDULE_WEEKLY_KEEPS_PARITY_HINT,
    SCHEDULE_WEEK_EVEN_HEADER,
    SCHEDULE_WEEK_EVERY_HEADER,
    SCHEDULE_WEEK_ODD_HEADER,
    SEARCH_EMPTY_RESULTS_TEXT,
    format_attachment_line,
    homework_edit_value_lines,
    to_plain_text,
)

# Подпись для заданий без определённого предмета (LLM не смогла его найти).
NO_SUBJECT_LABEL = HOMEWORK_NO_SUBJECT_TEXT
EMPTY_LIST_TEXT = "Заданий пока нет."

# Пометка просроченного задания: срок уже прошёл, а пользователь его не сдал.
OVERDUE_MARK = " ⚠️ (просрочено)"

# Переключатель архива внизу списка: подписи из раздела 13.1 UX-контракта.
ARCHIVE_SHOW_BUTTON_TEXT = BTN_ARCHIVE
ARCHIVE_HIDE_BUTTON_TEXT = BTN_ACTUAL
ARCHIVE_SHOW_CALLBACK = "list:archive:1"
ARCHIVE_HIDE_CALLBACK = "list:archive:0"

# Сортировка списка заданий: по срочности (дефолт в боте) или по предметам.
SORT_BY_SUBJECT = "subject"
SORT_BY_DEADLINE = "deadline"
SORT_TO_SUBJECT_BUTTON_TEXT = "📚 По предметам"
SORT_TO_DEADLINE_BUTTON_TEXT = "🔥 По срочности"
SORT_SWITCH_CALLBACK_PREFIX = "list:sort:"

# Пометка просроченного задания в списке по срочности: красный маркер виднее
# мягкого «⚠️» из группировки по предметам.
OVERDUE_URGENT_MARK = " 🔴 просрочено"

# Поиск по заданиям (Шаг 11.2).
SEARCH_EMPTY_TEMPLATE = "По запросу «{query}» ничего не найдено."

# Лимит длины сообщения Telegram.
TEXT_LIMIT = 4096
# Описание в тексте обрезаем до 100 символов, в подписи кнопки — до 30.
DESCRIPTION_TEXT_LIMIT = 100
DESCRIPTION_BUTTON_LIMIT = 30
ELLIPSIS = "…"

# Политика публикации: значения совпадают с бэкендом (crud.POSTING_POLICY_*).
POSTING_POLICY_OWNER_ONLY = "owner_only"
POSTING_POLICY_EVERYONE = "everyone"

# Список участников: заголовок и лимит длины имени в подписи кнопки.
MEMBER_LIST_HEADER = "Участники группы"
MEMBER_NAME_BUTTON_LIMIT = 28

# Подсказка в текстовых FSM-шагах, если пришло медиа/стикер вместо текста.
TEXT_EXPECTED_HINT = (
    "Сейчас ожидается текстовый ответ. Пожалуйста, отправьте текст "
    "или нажмите «❌ Отмена»."
)

# Объединённый экран «👥 Группа» и отдельные настройки (Шаг 19).
GROUP_SCREEN_HEADER = "👥 <b>Группа</b>"
GROUP_NAME_FALLBACK = "без названия"
GROUP_MEMBERS_HEADER_TEMPLATE = "<b>Участники ({count}):</b>"
GROUP_ROLE_OWNER = "👑 владелец"
GROUP_ROLE_CAN_POST = "✏️ ведёт ДЗ группы"
GROUP_ROLE_MEMBER = "👀 только чтение"
GROUP_SETTINGS_HEADER = "⚙️ <b>Настройки группы</b>"
GROUP_SETTINGS_PAGE_SIZE = 4
LEAVE_CONFIRM_TEXT = (
    "Выйти из группы? Вы больше не будете видеть её задания и расписание."
)
LEAVE_OWNER_WARNING = (
    "Вы владелец. После выхода владение перейдёт случайному участнику; "
    "если вы последний — группа удалится вместе с заданиями и расписанием."
)
GROUP_SETTINGS_HINT = (
    "Права на групповые ДЗ, передача владения и выход из группы."
)

# Предпросмотр черновика ДЗ.
DRAFT_HEADER = "Понял так:"
DRAFT_NO_SUBJECT = "предмет не определён"
DRAFT_NO_DEADLINE = "не указан"
DRAFT_DUPLICATE_PREFIX = "Похоже, это уже было:"
# Пометка, что срок подставлен по расписанию группы (бэкенд, Шаг 10.2).
DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX = " (по расписанию)"
# Приложенные к черновику файлы (Шаг 12.2): счётчик, а не список имён — имена
# у фото из Telegram отсутствуют, а `file_id` пользователю ничего не говорят.
DRAFT_ATTACHMENTS_PREFIX = "Вложения:"

# --- Личные задания и область черновика (Шаг 23.2) ---

# Пометка личного задания: в списках ДЗ и поиске — полная, в компактных
# строках расписания — только замок (там каждый символ на счету).
PERSONAL_MARK = "🔒 Личное"
PERSONAL_MARK_COMPACT = "🔒"

# Область черновика: групповое задание видно всем, личное — только автору.
HOMEWORK_SCOPE_GROUP = "group"
HOMEWORK_SCOPE_PERSONAL = "personal"
SCOPE_GROUP_LABEL = "👥 Для группы"
SCOPE_PERSONAL_LABEL = "👤 Только для себя"
# Пометка для участника без права публикации: переключать нечего, поэтому
# вместо кнопки — пояснение, что задание сохранится личным.
SCOPE_PERSONAL_ONLY_HINT = "👤 Личное задание (видно только вам)"
SCOPE_TOGGLE_TO_PERSONAL_TEXT = "👤 Сделать личным"
SCOPE_TOGGLE_TO_GROUP_TEXT = "👥 Сделать групповым"
SCOPE_TOGGLE_CALLBACK = "homework.add.preview.scope"

# --- Редактирование и удаление задания (Шаг 23.2) ---

EDIT_BUTTON_TEXT = "✏️ Изменить"
DELETE_BUTTON_TEXT = "🗑 Удалить"
EDIT_CALLBACK_PREFIX = "hw_edit:"
DELETE_CALLBACK_PREFIX = "hw_del:"
DELETE_CONFIRM_CALLBACK_PREFIX = "hw_del_ok:"
DELETE_CANCEL_CALLBACK_PREFIX = "hw_del_cancel:"
EDIT_BACK_CALLBACK = "hw_edit_back"
EDIT_SUBJECT_CALLBACK_PREFIX = "hw_ed_subj:"
EDIT_SUBJECT_CLEAR_CALLBACK_PREFIX = "hw_ed_subj_clear:"
EDIT_DESCRIPTION_CALLBACK_PREFIX = "hw_ed_desc:"
EDIT_DEADLINE_CALLBACK_PREFIX = "hw_ed_date:"
EDIT_DEADLINE_SCHEDULE_CALLBACK_PREFIX = "hw_ed_date_sched:"
EDIT_DEADLINE_NONE_CALLBACK_PREFIX = "hw_ed_date_none:"
EDIT_DEADLINE_INPUT_CALLBACK_PREFIX = "hw_ed_date_input:"
EDIT_ATTACHMENTS_CALLBACK_PREFIX = "hw_ed_att:"
EDIT_ATTACHMENT_DELETE_CALLBACK_PREFIX = "hw_ed_att_del:"
EDIT_ATTACHMENT_ADD_CALLBACK_PREFIX = "hw_ed_att_add:"
EDIT_CANCEL_CALLBACK_PREFIX = "hw_ed_cancel:"

# LLM-правка существующего ДЗ (Шаг 29.6b). Старые `hw_edit:*` остаются
# рабочими алиасами в хендлере, а новые кнопки несут канонические Action ID.
EDIT_START_CALLBACK_PREFIX = "homework.edit.start:"
EDIT_PREVIEW_APPLY_CALLBACK_PREFIX = "homework.edit.preview.apply:"
EDIT_PREVIEW_CLARIFY_CALLBACK_PREFIX = "homework.edit.preview.clarify:"
EDIT_PREVIEW_BACK_CALLBACK_PREFIX = "homework.edit.preview.back:"
EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX = "homework.edit.preview.cancel:"
EDIT_MANUAL_CALLBACK_PREFIX = "homework.edit.manual:"
EDIT_MANUAL_SUBJECT_CALLBACK_PREFIX = "homework.edit.manual.subject:"
EDIT_MANUAL_DESCRIPTION_CALLBACK_PREFIX = "homework.edit.manual.description:"
EDIT_MANUAL_DEADLINE_CALLBACK_PREFIX = "homework.edit.manual.deadline:"
EDIT_MANUAL_DEADLINE_NONE_CALLBACK_PREFIX = (
    "homework.edit.manual.deadline.none:"
)

# --- Карточка задания и вложения (Шаг 29.5a) ---
# Контекст списка в callback: `<archive>:<sort>:<page>:<source>`; source — list
# или search, чтобы «Назад» вернул в список-источник.
CARD_CALLBACK_PREFIX = "hw_card:"
CARD_BACK_CALLBACK_PREFIX = "hw_back:"
CARD_TOGGLE_CALLBACK_PREFIX = "hw_toggle:"
FILES_BACK_CALLBACK_PREFIX = "hw_files_back:"
FILES_DELETE_CALLBACK_PREFIX = "hw_files_del:"
ADD_START_CALLBACK = "homework.add.start"
# Добавление ДЗ: канонические callback'и совпадают с Action ID каталога.
# Старые `hw:*` остаются рабочими алиасами в хендлере.
ADD_PREVIEW_CONFIRM_CALLBACK = "homework.add.preview.confirm"
ADD_PREVIEW_CLARIFY_CALLBACK = "homework.add.preview.clarify"
ADD_PREVIEW_CANCEL_CALLBACK = "homework.add.preview.cancel"
ADD_PREVIEW_DUPLICATE_SKIP_CALLBACK = "homework.add.preview.duplicate.skip"
ADD_PREVIEW_DUPLICATE_FORCE_CALLBACK = "homework.add.preview.duplicate.force"
ADD_MANUAL_SUBJECT_CALLBACK = "homework.add.manual.subject"
ADD_MANUAL_DESCRIPTION_CALLBACK = "homework.add.manual.description"
ADD_MANUAL_DEADLINE_CALLBACK = "homework.add.manual.deadline"
ADD_MANUAL_DEADLINE_NONE_CALLBACK = "homework.add.manual.deadline.none"
SEARCH_NEW_CALLBACK = "search:new"
SEARCH_BACK_CALLBACK = "search:back"

EDIT_MENU_HEADER = "✏️ <b>Изменить задание</b>"
EDIT_SCOPE_GROUP = "👥 Групповое"
EDIT_SCOPE_PERSONAL = "🔒 Личное"
EDIT_SUBJECT_BUTTON_TEXT = "📚 Предмет"
EDIT_DESCRIPTION_BUTTON_TEXT = "📝 Описание"
EDIT_DEADLINE_BUTTON_TEXT = "📅 Срок"
EDIT_ATTACHMENTS_BUTTON_TEMPLATE = "📎 Вложения ({count}/{limit})"
EDIT_BACK_BUTTON_TEXT = "◀️ Назад"
EDIT_CANCEL_BUTTON_TEXT = "❌ Отмена"
EDIT_SUBJECT_PROMPT = (
    "Напишите новый предмет одним сообщением.\n"
    "Чтобы убрать предмет, отправьте «-»."
)
EDIT_DESCRIPTION_PROMPT = "Напишите новое описание задания:"
EDIT_DEADLINE_PROMPT = (
    "Введите срок: ДД.ММ.ГГГГ, ДД.ММ или ГГГГ-ММ-ДД (например, 15.12.2026)."
)
EDIT_DEADLINE_INVALID_TEXT = (
    "Не понял дату. Введите её как ДД.ММ.ГГГГ, ДД.ММ или ГГГГ-ММ-ДД."
)
EDIT_DESCRIPTION_EMPTY_TEXT = "Описание не может быть пустым. Напишите текст задания."
EDIT_ATTACHMENT_PROMPT = (
    "Пришлите фото или документ до 10 МБ — он добавится к заданию."
)
EDIT_ATTACHMENT_TOO_LARGE_TEXT = "Файл слишком большой (максимум 10 МБ)."
EDIT_ATTACHMENTS_LIMIT_TEXT = "К заданию уже приложено 5 файлов."
EDIT_NOT_ALLOWED_TEXT = "Нет прав на изменение этого задания."
EDIT_STALE_TEXT = "Задание не найдено или недоступно."
EDIT_SAVED_TEXT = "✅ Задание обновлено"
EDIT_CANCELLED_TEXT = "Изменения отменены."
EDIT_DELETE_CONFIRM_HEADER = HOMEWORK_DELETE_CONFIRM_TEXT
EDIT_DELETE_CONFIRM_HINT = ""
EDIT_DELETE_CONFIRM_BUTTON_TEXT = BTN_YES_DELETE
EDIT_DELETE_DONE_TEXT = "✅ Задание удалено"
EDIT_DEADLINE_MENU_HEADER = "📅 <b>Срок задания</b>"
EDIT_DEADLINE_SCHEDULE_BUTTON_TEXT = "📆 По расписанию"
EDIT_DEADLINE_NONE_BUTTON_TEXT = "🚫 Без срока"
EDIT_DEADLINE_INPUT_BUTTON_TEXT = "✏️ Ввести дату"
EDIT_ATTACHMENTS_HEADER_TEMPLATE = "📎 <b>Вложения ({count}/{limit})</b>"
EDIT_ATTACHMENTS_EMPTY_TEXT = "Файлов пока нет."
EDIT_ATTACHMENT_ADD_BUTTON_TEXT = "➕ Добавить файл"
EDIT_ATTACHMENT_NAME_TEMPLATE = "Вложение {number}"
EDIT_ATTACHMENT_DELETE_BUTTON_TEMPLATE = "❌ {name}"
EDIT_ATTACHMENT_BUTTON_NAME_LIMIT = 28
# Сколько вложений принимает одно задание (совпадает с бэкендом).
MAX_HOMEWORK_ATTACHMENTS = 5

# Вложения в списке ДЗ: пометка в тексте и кнопка отправки файлов (Шаг 12.2).
ATTACHMENT_MARK_TEMPLATE = " 📎{count}"
ATTACHMENT_BUTTON_TEMPLATE = "📎 Файлы ({count})"
ATTACHMENT_FILES_CALLBACK_PREFIX = "files:"

# Расписание: `weekday` в бэкенде — 0 = понедельник … 6 = воскресенье.
WEEKDAY_NAMES = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)
WEEKDAY_SHORT_NAMES = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
SCHEDULE_EMPTY_TEXT = "Расписание пока не заполнено."
# Экран «расписания нет вообще»: задания можно вести и без него.
SCHEDULE_EMPTY_HINT_TEXT = (
    "Расписание пока не заполнено.\n\n"
    "Задания можно вести и без расписания — список всегда доступен по /list."
)
SCHEDULE_SUBJECT_BUTTON_LIMIT = 25
SCHEDULE_ADD_BUTTON_TEXT = BTN_ADD_LESSON
SCHEDULE_ADD_CALLBACK = "sched_add:start"

# Быстрое заполнение одного дня одним сообщением (Шаг 19): день уже выбран,
# поэтому просим сразу предметы — перечислением, с чётностью в режиме 2 недель.
SCHEDULE_DAY_FILL_PROMPT_WEEKLY = (
    "Напишите один предмет или сразу все пары на <b>{day}</b> одним "
    "сообщением (например: «Математика, физика, английский»):"
)
SCHEDULE_DAY_FILL_PROMPT_BIWEEKLY = (
    "Напишите один предмет или сразу все пары на <b>{day}</b> одним "
    "сообщением — можно указать чётность (например: «Математика, физика "
    "(чёт), история (нечёт)»):"
)
SCHEDULE_DAY_FILL_EMPTY_TEXT = (
    "Не удалось распознать предметы, попробуйте написать иначе"
)
SCHEDULE_DAY_FILL_ADDED_TEMPLATE = "✅ Добавлено пар: {count}"
SCHEDULE_DAY_ADDED_TEXT = "✅ Пара добавлена."

# Просмотр по дням (Шаг 14.3а): подписи источника, пустой день и блок «Вне пар».
SCHEDULE_SOURCE_PERSONAL = BTN_SCOPE_PERSONAL
SCHEDULE_SOURCE_GROUP = BTN_SCOPE_GROUP
SCHEDULE_DAY_EMPTY_TEXT = SCHEDULE_NO_LESSONS_TEXT
SCHEDULE_OUTSIDE_HEADER = "📌 <b>Вне пар:</b>"
SCHEDULE_NO_DESCRIPTION = "без описания"
SCHEDULE_NAV_TODAY = "today"
SCHEDULE_NAV_TOMORROW = "tomorrow"
SCHEDULE_NAV_THIS_WEEK = "this_week"
SCHEDULE_NAV_NEXT_WEEK = "next_week"
# Старый callback `sched_view:week` (до Шага 22.2) — алиас текущей недели:
# кнопки, отправленные до обновления, продолжают работать.
SCHEDULE_NAV_WEEK = "week"
SCHEDULE_NAV_ALIASES = {SCHEDULE_NAV_WEEK: SCHEDULE_NAV_THIS_WEEK}
SCHEDULE_NAV_LABELS = {
    SCHEDULE_NAV_TODAY: "Сегодня",
    SCHEDULE_NAV_TOMORROW: "Завтра",
    SCHEDULE_NAV_THIS_WEEK: "Эта неделя",
    SCHEDULE_NAV_NEXT_WEEK: "Следующая неделя",
}
# Недельные вкладки в порядке кнопок: два ряда по две.
SCHEDULE_NAV_ROWS = (
    (SCHEDULE_NAV_TODAY, SCHEDULE_NAV_TOMORROW),
    (SCHEDULE_NAV_THIS_WEEK, SCHEDULE_NAV_NEXT_WEEK),
)
SCHEDULE_WEEK_HEADERS = {
    SCHEDULE_NAV_THIS_WEEK: "Эта неделя",
    SCHEDULE_NAV_NEXT_WEEK: "Следующая неделя",
}
# Заголовок недели в тексте: «📅 Эта неделя»; чётность — отдельной строкой.
SCHEDULE_WEEK_EMPTY_TEXT = SCHEDULE_NO_LESSONS_TEXT
# Пустая область просмотра: ни общего, ни личного расписания.
SCHEDULE_VIEW_TITLE = "📅 <b>Расписание</b>"
# Подпись пары в тексте: номер пары, если он известен, иначе маркер «•».
SCHEDULE_SLOT_BULLET = "•"
SCHEDULE_SETUP_BUTTON_TEXT = "⚙️ Настроить"
SCHEDULE_SETUP_CALLBACK = "sched_cfg"
# «Назад» из schedule.manage читает вкладку и область из контекста навигации
# (FSM), поэтому возвращает ровно тот экран, из которого открыли настройку.
SCHEDULE_BACK_CALLBACK = "sched_back"
SCHEDULE_BACK_TO_VIEW_CALLBACK = "sched_view:today"
SCHEDULE_EDIT_BACK_TEXT = "◀️ К выбору дня"

# Режимы расписания и типы недели слота (Шаг 13.3). Значения совпадают с
# бэкендом (crud.SCHEDULE_MODE_*, crud.WEEK_TYPE_*).
SCHEDULE_MODE_WEEKLY = "weekly"
SCHEDULE_MODE_BIWEEKLY = "biweekly"
WEEK_TYPE_EVERY = "every"
WEEK_TYPE_ODD = "odd"
WEEK_TYPE_EVEN = "even"
PARITY_ODD = "odd"
PARITY_EVEN = "even"
PARITY_WEEK_LABELS = {
    PARITY_ODD: "нечётная неделя",
    PARITY_EVEN: "чётная неделя",
}
# Подсказки при добавлении одной пары.
SUBJECT_PROMPT_SINGLE_TEMPLATE = "День: {day}. Напишите название предмета:"
SUBJECT_PROMPT_WITH_TYPE_TEMPLATE = (
    "День: {day} ({week_type}). Напишите название предмета:"
)
WEEK_TYPE_PROMPT_TEMPLATE = "День: {day}. На какой неделе проходит предмет?"
WEEK_TYPE_LABELS = {
    WEEK_TYPE_EVERY: "каждую неделю",
    WEEK_TYPE_ODD: "нечётная",
    WEEK_TYPE_EVEN: "чётная",
}

# Шапка режима «две недели»: используется на экранах настройки, в просмотре
# неделя теперь подписана своей чётностью в заголовке.
SCHEDULE_BIWEEKLY_HEADER = "📅 Режим: 2 недели"
SCHEDULE_PARITY_SUFFIXES = {
    PARITY_ODD: " (сейчас нечётная)",
    PARITY_EVEN: " (сейчас чётная)",
}
# Подпись чётности в заголовке недели: «Эта неделя (нечётная)».
SCHEDULE_PARITY_HEADER_LABELS = {
    PARITY_ODD: "нечётная",
    PARITY_EVEN: "чётная",
}
# Пометки мигающих слотов — только в подписях кнопок удаления (в тексте пар
# номер и предмет, без чётности: она уже сказана в заголовке недели).
WEEK_TYPE_SUFFIXES = {
    WEEK_TYPE_ODD: " (нечёт)",
    WEEK_TYPE_EVEN: " (чёт)",
}
# Пояснение для режима одной недели, когда в расписании остались odd/even-слоты.
SCHEDULE_PARITY_UNUSED_HINT = (
    "ℹ️ Пары с пометкой (чёт)/(нечёт) не учитываются в сроках, "
    "пока включён режим одной недели."
)
# Управление режимом в клавиатуре владельца (ниже кнопки добавления).
SCHEDULE_ENABLE_BIWEEKLY_BUTTON_TEXT = "🔁 Режим: 2 недели (чёт/нечёт)"
SCHEDULE_CHANGE_PARITY_BUTTON_TEXT = "🔄 Сменить чётность недели"
SCHEDULE_ENABLE_WEEKLY_BUTTON_TEXT = "🔁 Режим: 1 неделя"
SCHEDULE_ENABLE_BIWEEKLY_CALLBACK = "sched_mode:biweekly"
SCHEDULE_ENABLE_WEEKLY_CALLBACK = "sched_mode:weekly"

# Импорт расписания (Шаг 14.3б): предпросмотр распознанных слотов и кнопка
# возврата к расписанию после сохранения.
SCHEDULE_IMPORT_HEADER = "📥 <b>Распознанное расписание</b>"
SCHEDULE_IMPORT_SCOPE_LINE_TEMPLATE = "Область импорта: {scope}"
SCHEDULE_IMPORT_COUNT_TEMPLATE = "Распознано пар: {count}"
# Двухнедельный импорт разделяется на два блока, а не смешивается с метками
# (чёт)/(нечёт) у каждого предмета.
SCHEDULE_IMPORT_ODD_HEADER = "📆 <b>Нечётная неделя</b>"
SCHEDULE_IMPORT_EVEN_HEADER = "📆 <b>Чётная неделя</b>"
SCHEDULE_IMPORT_NEW_SUBJECTS_TEMPLATE = (
    "✨ Новые предметы (будут созданы): {subjects}"
)
SCHEDULE_IMPORT_NEW_SLOT_MARK = " ✨"
SCHEDULE_IMPORT_TRUNCATED_TEMPLATE = "Показаны первые {shown} из {total}"
SCHEDULE_OPEN_BUTTON_TEXT = "📅 Открыть расписание"
SCHEDULE_OPEN_CALLBACK = SCHEDULE_BACK_TO_VIEW_CALLBACK


def _truncate(text: str, limit: int) -> str:
    """Обрезать строку до `limit` символов, добавив многоточие."""
    if len(text) <= limit:
        return text
    return text[:limit] + ELLIPSIS


def _escape(text: str) -> str:
    """Экранировать HTML во всём, что пришло от LLM или пользователя.

    Сначала снимаем случайную разметку (`<b>`, экранированные сущности):
    иначе LLM-текст показывает пользователю теги буквально. Затем экранируем
    остаток, чтобы Telegram не разобрал его как HTML.
    """
    return html.escape(to_plain_text(text), quote=False)


def _deadline_as_date(value: object) -> date | None:
    """Разобрать дедлайн в `date`; мусор и None дают None.

    Принимает ISO-строку (`"2026-10-15"`), `date` или `datetime`. Отдельная
    функция нужна, чтобы сравнение срока с сегодняшним днём (пометка
    просрочки) и его показ в тексте трактовали входные данные одинаково.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def format_deadline(value: object) -> str | None:
    """Привести дедлайн к «дд.мм», иначе None.

    Принимает ISO-строку (`"2026-10-15"`), `date` или `datetime`; мусор и
    None дают None, чтобы вызывающий код не падал на неожиданном значении.
    """
    parsed = _deadline_as_date(value)
    if parsed is None:
        return None
    return f"{parsed.day:02d}.{parsed.month:02d}"


def _group_by_subject(
    items: list[dict],
) -> list[tuple[str | None, list[dict]]]:
    """Сгруппировать задания по предмету в порядке появления.

    Пустой предмет (None или "") уходит в группу «Без предмета» и всегда
    идёт последней.
    """
    groups: dict[str | None, list[dict]] = {}
    order: list[str | None] = []
    for item in items:
        subject = item.get("subject") or None
        if subject not in groups:
            groups[subject] = []
            order.append(subject)
        groups[subject].append(item)
    order = [subject for subject in order if subject is not None]
    if None in groups:
        order.append(None)
    return [(subject, groups[subject]) for subject in order]


def _context_suffix(
    archive_context: tuple[bool, str] | None,
    page: int = 0,
    source: str = "list",
) -> str:
    """Контекст списка для callback карточки: архив, сортировка, страница."""
    include_archived, sort_by = archive_context or (False, SORT_BY_DEADLINE)
    return f"{1 if include_archived else 0}:{sort_by}:{page}:{source}"


def _card_callback(
    item: dict,
    archive_context: tuple[bool, str] | None,
    page: int = 0,
    source: str = "list",
) -> str:
    """Callback открытия карточки с сохранением контекста списка."""
    suffix = _context_suffix(archive_context, page, source)
    return f"{CARD_CALLBACK_PREFIX}{item['id']}:{suffix}"


def _item_buttons(
    number: int,
    item: dict,
    archive_context: tuple[bool, str] | None = None,
    page: int = 0,
    source: str = "list",
) -> list[list[InlineKeyboardButton]]:
    """Одна кнопка на задание: строка списка открывает карточку.

    Действия (отметка, файлы, правка, удаление) живут только в карточке —
    в списке их нет (раздел 7.1 UX-контракта).
    """
    raw_description = item.get("description") or ""
    # В подписи кнопки HTML не экранируем: Telegram не разбирает разметку в
    # тексте инлайн-кнопок, поэтому «&amp;» показался бы пользователю буквально.
    button_label = _truncate(raw_description, DESCRIPTION_BUTTON_LIMIT)
    return [
        [
            InlineKeyboardButton(
                text=f"📋 {number}. {button_label}",
                callback_data=_card_callback(item, archive_context, page, source),
            )
        ]
    ]


def _render(
    items: list[dict],
    telegram_user_id: int,
    shown: int,
    total: int,
    reference_date: date,
    archive_context: tuple[bool, str] | None = None,
    page: int = 0,
    source: str = "list",
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Собрать текст и клавиатуру для первых `shown` заданий.

    `reference_date` — «сегодня» для пометки просрочки; передаётся снаружи,
    чтобы тесты не зависели от календаря.
    """
    lines: list[str] = []
    rows: list[list[InlineKeyboardButton]] = []
    number = 0

    for subject, group_items in _group_by_subject(items[:shown]):
        label = subject if subject is not None else NO_SUBJECT_LABEL
        lines.append(f"<b>{_escape(label)}</b>")
        for item in group_items:
            number += 1
            raw_description = item.get("description") or ""
            # Сначала обрезаем сырой текст, потом экранируем: иначе можно
            # разрезать HTML-сущность (&amp;) пополам.
            line = f"{number}. {_escape(_truncate(raw_description, DESCRIPTION_TEXT_LIMIT))}"
            deadline_date = _deadline_as_date(item.get("deadline"))
            deadline = format_deadline(deadline_date)
            if deadline is not None:
                line += f" до {deadline}"
            completed = telegram_user_id in (item.get("completed_by") or [])
            if completed:
                line += " ✅"
            elif deadline_date is not None and deadline_date < reference_date:
                # Просрочку помечаем только невыполненному заданию: для сданной
                # работы «просрочено» — шум, пользователю важен один маркер.
                line += OVERDUE_MARK
            # Сколько файлов приложено к заданию (Шаг 12.2). Считаем по длине
            # списка из ответа бэкенда, сами file_id в тексте не показываем.
            attachments_count = len(item.get("attachments") or [])
            if attachments_count:
                line += ATTACHMENT_MARK_TEMPLATE.format(count=attachments_count)
            if item.get("is_personal"):
                # Личное задание видно только автору (Шаг 23.2) — пометка
                # объясняет, почему его нет у остальных участников.
                line += f" {PERSONAL_MARK}"
            lines.append(line)
            rows.extend(
                _item_buttons(number, item, archive_context, page, source)
            )

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    keyboard = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    return "\n".join(lines), keyboard


def _render_urgent(
    items: list[dict],
    telegram_user_id: int,
    shown: int,
    total: int,
    reference_date: date,
    archive_context: tuple[bool, str] | None = None,
    page: int = 0,
    source: str = "list",
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Список в порядке необходимости (по сроку) + кнопки действий.

    Задания идут в порядке ответа бэкенда (`sort_by=deadline`: сначала
    ближайшие сроки, просроченные — самыми первыми, без срока — в конце),
    без группировки по предмету: пользователю важен один порядок «что делать
    раньше». Предмет виден в каждой карточке, иначе строки неотличимы.
    """
    lines: list[str] = []
    rows: list[list[InlineKeyboardButton]] = []
    number = 0

    for item in items[:shown]:
        number += 1
        raw_description = item.get("description") or ""
        description = _escape(_truncate(raw_description, DESCRIPTION_TEXT_LIMIT))
        subject = item.get("subject")
        if subject:
            line = f"{number}. <b>{_escape(subject)}</b> — {description}"
        else:
            line = f"{number}. {description}"

        deadline_date = _deadline_as_date(item.get("deadline"))
        deadline = format_deadline(deadline_date)
        if deadline is not None:
            line += f" до {deadline}"
        completed = telegram_user_id in (item.get("completed_by") or [])
        if completed:
            line += " ✅"
        elif deadline_date is not None and deadline_date < reference_date:
            line += OVERDUE_URGENT_MARK
        attachments_count = len(item.get("attachments") or [])
        if attachments_count:
            line += ATTACHMENT_MARK_TEMPLATE.format(count=attachments_count)
        if item.get("is_personal"):
            line += f" {PERSONAL_MARK}"
        lines.append(line)
        rows.extend(
            _item_buttons(number, item, archive_context, page, source)
        )

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    keyboard = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    return "\n".join(lines), keyboard


def _sort_toggle_row(
    sort_by: str, include_archived: bool
) -> list[InlineKeyboardButton]:
    """Одна кнопка-переключатель сортировки (1 тап: срочность ↔ предметы)."""
    archive_flag = 1 if include_archived else 0
    if sort_by == SORT_BY_DEADLINE:
        text = SORT_TO_SUBJECT_BUTTON_TEXT
        target = SORT_BY_SUBJECT
    else:
        text = SORT_TO_DEADLINE_BUTTON_TEXT
        target = SORT_BY_DEADLINE
    return [
        InlineKeyboardButton(
            text=text,
            callback_data=f"{SORT_SWITCH_CALLBACK_PREFIX}{target}:{archive_flag}",
        )
    ]


def _archive_toggle_row(
    include_archived: bool, sort_by: str | None = None
) -> list[InlineKeyboardButton]:
    """Одна кнопка-переключатель архива (нижней строкой списка).

    С `sort_by` в callback добавляется текущая сортировка: иначе переключение
    архива сбрасывало бы выбранный вид списка.
    """
    if include_archived:
        text = ARCHIVE_HIDE_BUTTON_TEXT
        base = ARCHIVE_HIDE_CALLBACK
    else:
        text = ARCHIVE_SHOW_BUTTON_TEXT
        base = ARCHIVE_SHOW_CALLBACK
    callback = base if sort_by is None else f"{base}:{sort_by}"
    return [InlineKeyboardButton(text=text, callback_data=callback)]


def _add_row() -> list[InlineKeyboardButton]:
    """Primary «➕ Добавить»: открывает существующий ввод свободного текста."""
    return [InlineKeyboardButton(text=BTN_ADD, callback_data=ADD_START_CALLBACK)]


def format_homework_list(
    items: list[dict],
    telegram_user_id: int,
    limit: int = 30,
    today: date | None = None,
    include_archived: bool = False,
    show_archive_toggle: bool = False,
    sort_by: str = SORT_BY_SUBJECT,
    show_sort_toggle: bool = False,
    show_add: bool = False,
    page: int = 0,
    source: str = "list",
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Отформатировать список ДЗ: текст (HTML) и клавиатуру.

    Каждая строка списка — одна кнопка «📋 N. …», которая открывает карточку
    задания (`docs/BOT_UX.md`, 7.1). Действий над заданием в списке нет:
    отметка, файлы, правка и удаление живут в карточке.

    Возвращает `(text, keyboard)`. Для пустого списка — текст пустого
    состояния; управляющие кнопки (добавить/сортировка/архив) остаются, иначе
    из пустого архива было бы не выбраться. Если заданий больше `limit`,
    показываем первые `limit` и подписываем, сколько всего. Если даже урезанный
    текст не влезает в лимит Telegram (4096), показываем меньше заданий и
    обновляем подпись «Показаны первые N из M».

    `today` — «сегодня» для пометки просрочки: инъектируется, чтобы тест на
    границу не зависел от календаря (как `today` в `crud.list_homework`).
    `include_archived`/`show_archive_toggle` описывают активный фильтр списка.
    `sort_by` — `deadline` (по срочности) или `subject` (по предметам).
    `show_add` — primary «➕ Добавить» (список заданий, не поиск).
    `page`/`source` попадают в callback карточки, чтобы «Назад» вернул в тот же
    список: страницу, сортировку, фильтр архива и источник (`list`/`search`).
    """
    reference_date = today or date.today()
    render = _render_urgent if sort_by == SORT_BY_DEADLINE else _render

    def control_rows() -> list[list[InlineKeyboardButton]]:
        rows: list[list[InlineKeyboardButton]] = []
        if show_add:
            rows.append(_add_row())
        if show_sort_toggle:
            rows.append(_sort_toggle_row(sort_by, include_archived))
        if show_archive_toggle:
            rows.append(
                _archive_toggle_row(
                    include_archived, sort_by if show_sort_toggle else None
                )
            )
        return rows

    if not items:
        if not (show_archive_toggle or show_add):
            return EMPTY_LIST_TEXT, None
        # Архив показан, но и он пуст — говорим об этом отдельным текстом.
        text = EMPTY_ARCHIVE_LIST_TEXT if include_archived else EMPTY_ACTUAL_LIST_TEXT
        return text, InlineKeyboardMarkup(inline_keyboard=control_rows())

    total = len(items)
    shown = max(1, min(total, limit))
    while True:
        text, keyboard = render(
            items,
            telegram_user_id,
            shown,
            total,
            reference_date,
            archive_context=(include_archived, sort_by),
            page=page,
            source=source,
        )
        if len(text) <= TEXT_LIMIT or shown <= 1:
            break
        shown -= 1

    rows = control_rows()
    if rows:
        rows = list(keyboard.inline_keyboard) + rows if keyboard is not None else rows
        keyboard = InlineKeyboardMarkup(inline_keyboard=rows)

    return text, keyboard


def format_search_results(
    items: list[dict],
    telegram_user_id: int,
    query: str,
    limit: int = 20,
    today: date | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Собрать результаты поиска: заголовок с запросом + тот же список.

    Строки результаты используют общий список (`format_homework_list`), поэтому
    строка открывает ту же карточку, что и `homework.list` (раздел 8.3).
    Отдельных «поисковых» действий у заданий нет; внизу — только «🔍 Новый
    запрос» и «◀️ Назад» в `search.prompt`.
    """
    navigation = [
        [
            InlineKeyboardButton(text=BTN_NEW_SEARCH, callback_data=SEARCH_NEW_CALLBACK),
            InlineKeyboardButton(text=BTN_BACK, callback_data=SEARCH_BACK_CALLBACK),
        ]
    ]
    if not items:
        return SEARCH_EMPTY_RESULTS_TEXT, InlineKeyboardMarkup(
            inline_keyboard=navigation
        )

    list_text, keyboard = format_homework_list(
        items,
        telegram_user_id,
        limit=limit,
        today=today,
        show_archive_toggle=False,
        show_add=False,
        source="search",
    )
    rows = list(keyboard.inline_keyboard) if keyboard is not None else []
    rows.extend(navigation)
    header = f"🔍 <b>Найдено по запросу «{_escape(query)}»:</b>\n\n"
    return header + list_text, InlineKeyboardMarkup(inline_keyboard=rows)


def format_homework_draft(
    draft: dict,
    attachments_count: int = 0,
    scope: str = HOMEWORK_SCOPE_GROUP,
    can_toggle_scope: bool = False,
) -> str:
    """Собрать предпросмотр черновика ДЗ (HTML) для подтверждения.

    `draft` — ответ бэкенда (`HomeworkDraftOut`): subject, description, deadline,
    needs_clarification, clarification_question, is_duplicate,
    duplicate_description. Всё, что пришло от LLM, экранируется: сообщение
    уходит с `parse_mode=HTML`.

    `attachments_count` — сколько файлов пользователь уже приложил к черновику
    (оно живёт в FSM, а не в ответе бэкенда: подтверждение файлы только
    принимает). Ноль — строки о вложениях нет, чтобы предпросмотр текстового
    задания выглядел как раньше.

    `scope`/`can_toggle_scope` (Шаг 23.2) — область будущего задания. Участник
    с правом публикации видит «👥 Для группы» и может переключить на личное;
    участник без права видит прямое объяснение, что задание станет личным.
    """
    subject = draft.get("subject")
    description = draft.get("description") or ""
    deadline = format_deadline(draft.get("deadline"))
    if deadline is not None and draft.get("deadline_from_schedule"):
        # Дату подобрал бэкенд по расписанию, а не пользователь — говорим об
        # этом прямо, иначе срок выглядит как выдуманный моделью.
        deadline_text = deadline + DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX
    elif deadline is not None:
        deadline_text = deadline
    else:
        deadline_text = DRAFT_NO_DEADLINE

    subject_text = _escape(subject) if subject else DRAFT_NO_SUBJECT
    if scope == HOMEWORK_SCOPE_PERSONAL:
        scope_text = (
            SCOPE_PERSONAL_LABEL if can_toggle_scope else SCOPE_PERSONAL_ONLY_HINT
        )
    else:
        scope_text = SCOPE_GROUP_LABEL

    lines = [
        f"<b>{DRAFT_HEADER}</b>",
        scope_text,
        f"Предмет: {subject_text}",
        # Сначала обрезаем сырой текст, потом экранируем — иначе можно разрезать
        # HTML-сущность (&amp;) пополам.
        f"Задание: {_escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))}",
        f"Срок: {deadline_text}",
    ]

    if attachments_count > 0:
        lines.append(f"{DRAFT_ATTACHMENTS_PREFIX} {attachments_count} шт.")

    if draft.get("needs_clarification"):
        question = draft.get("clarification_question") or DRAFT_NO_SUBJECT
        lines.append(f"❓ {_escape(question)}")

    if draft.get("is_duplicate"):
        # Показываем описание уже существующего задания, а если бэкенд его не
        # прислал — хотя бы текущее.
        existing = draft.get("duplicate_description") or description
        lines.append(
            f"{DRAFT_DUPLICATE_PREFIX} "
            f"{_escape(_truncate(existing, DESCRIPTION_TEXT_LIMIT))}"
        )

    return "\n".join(lines)


def format_homework_manual_draft(
    draft: dict,
    attachments_count: int = 0,
    scope: str = HOMEWORK_SCOPE_GROUP,
    can_toggle_scope: bool = False,
) -> str:
    """Предпросмотр ручного черновика, когда LLM недоступна.

    Те же поля, что у LLM-черновика, но заголовок честно говорит, что разбор
    не удался. Описание обязательно для сохранения, поэтому пустое поле
    показываем явно, а не оставляем строку пустой.
    """
    subject = draft.get("subject")
    description = (draft.get("description") or "").strip()
    deadline = format_deadline(draft.get("deadline"))
    deadline_text = deadline if deadline is not None else DRAFT_NO_DEADLINE

    subject_text = _escape(subject) if subject else HOMEWORK_MANUAL_NO_SUBJECT_TEXT
    description_text = (
        _escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))
        if description
        else HOMEWORK_MANUAL_NO_DESCRIPTION_TEXT
    )
    if scope == HOMEWORK_SCOPE_PERSONAL:
        scope_text = (
            SCOPE_PERSONAL_LABEL if can_toggle_scope else SCOPE_PERSONAL_ONLY_HINT
        )
    else:
        scope_text = SCOPE_GROUP_LABEL

    lines = [
        f"<b>{HOMEWORK_MANUAL_PREVIEW_TITLE}</b>",
        scope_text,
        f"Предмет: {subject_text}",
        f"Задание: {description_text}",
        f"Срок: {deadline_text}",
    ]
    if attachments_count > 0:
        lines.append(f"{DRAFT_ATTACHMENTS_PREFIX} {attachments_count} шт.")
    return "\n".join(lines)


# --- LLM-правка существующего ДЗ (Шаг 29.6b) ---


def format_homework_edit_prompt() -> str:
    """Приглашение написать свободную правку задания."""
    return HOMEWORK_EDIT_PROMPT_TEXT


def format_homework_edit_clarification(draft: dict) -> str:
    """Один уточняющий вопрос по правке; ответ пользователь пишет текстом."""
    question = draft.get("clarification_question") or "Что именно изменить?"
    return f"❓ {_escape(question)}\n\n{HOMEWORK_EDIT_CLARIFICATION_PROMPT_TEXT}"


def format_homework_edit_preview(draft: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Preview «было → станет» только для изменённых полей."""
    homework_id = int(draft.get("homework_id") or 0)
    has_changes = bool(draft.get("has_changes"))
    lines = [HOMEWORK_EDIT_PREVIEW_HEADER]
    if has_changes:
        lines.extend(
            _escape(line)
            for line in homework_edit_value_lines(
                list(draft.get("fields") or []),
                format_deadline=format_deadline,
            )
        )
    else:
        lines.append(HOMEWORK_EDIT_NO_CHANGES_TEXT)

    if has_changes:
        rows = [
            [
                InlineKeyboardButton(
                    text=BTN_APPLY,
                    callback_data=(
                        f"{EDIT_PREVIEW_APPLY_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
                InlineKeyboardButton(
                    text=BTN_CLARIFY,
                    callback_data=(
                        f"{EDIT_PREVIEW_CLARIFY_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
            ],
            [
                InlineKeyboardButton(
                    text=BTN_BACK,
                    callback_data=(
                        f"{EDIT_PREVIEW_BACK_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=(
                        f"{EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
            ],
        ]
    else:
        rows = [
            [
                InlineKeyboardButton(
                    text=BTN_BACK,
                    callback_data=(
                        f"{EDIT_PREVIEW_BACK_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=(
                        f"{EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX}{homework_id}"
                    ),
                ),
            ]
        ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def format_homework_edit_manual_fallback(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Ручной fallback правки: те же поля, что в старом edit-flow."""
    homework_id = int(item["id"])
    rows = [
        [
            InlineKeyboardButton(
                text=BTN_MANUAL_SUBJECT,
                callback_data=f"{EDIT_MANUAL_SUBJECT_CALLBACK_PREFIX}{homework_id}",
            ),
            InlineKeyboardButton(
                text=BTN_MANUAL_DESCRIPTION,
                callback_data=(
                    f"{EDIT_MANUAL_DESCRIPTION_CALLBACK_PREFIX}{homework_id}"
                ),
            ),
        ],
        [
            InlineKeyboardButton(
                text=BTN_MANUAL_DEADLINE,
                callback_data=f"{EDIT_MANUAL_DEADLINE_CALLBACK_PREFIX}{homework_id}",
            ),
            InlineKeyboardButton(
                text=BTN_MANUAL_NO_DEADLINE,
                callback_data=(
                    f"{EDIT_MANUAL_DEADLINE_NONE_CALLBACK_PREFIX}{homework_id}"
                ),
            ),
        ],
        [
            InlineKeyboardButton(
                text=BTN_BACK,
                callback_data=f"{EDIT_PREVIEW_BACK_CALLBACK_PREFIX}{homework_id}",
            ),
            InlineKeyboardButton(
                text=BTN_CANCEL,
                callback_data=(
                    f"{EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX}{homework_id}"
                ),
            ),
        ],
    ]
    return (
        HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT,
        InlineKeyboardMarkup(inline_keyboard=rows),
    )


def edit_prompt_keyboard(homework_id: int) -> InlineKeyboardMarkup:
    """Кнопки приглашения к правке: ручной fallback и отмена."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_EDIT_MANUAL,
                    callback_data=f"{EDIT_MANUAL_CALLBACK_PREFIX}{homework_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=BTN_CANCEL,
                    callback_data=(
                        f"{EDIT_PREVIEW_CANCEL_CALLBACK_PREFIX}{homework_id}"
                    ),
                )
            ],
        ]
    )


# --- Карточка редактирования и удаления задания (Шаг 23.2) ---


def _scope_label(item: dict) -> str:
    """Область задания в карточке: групповое или личное."""
    if item.get("is_personal"):
        return EDIT_SCOPE_PERSONAL
    return EDIT_SCOPE_GROUP


def _attachments_count(item: dict) -> int:
    return len(item.get("attachments") or [])


def format_homework_edit_menu(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Карточка задания в режиме правки: текущие поля + кнопки разделов.

    Заменяет отсутствующий в боте отдельный экран задания: пользователь видит,
    что именно он меняет, и попадает в нужный шаг одним тапом. Кнопка правки
    показывается только при `can_edit=True` (её наличие решает бэкенд).
    """
    subject = item.get("subject")
    description = item.get("description") or ""
    deadline = format_deadline(item.get("deadline"))
    if deadline is not None and item.get("deadline_from_schedule"):
        deadline_text = deadline + DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX
    elif deadline is not None:
        deadline_text = deadline
    else:
        deadline_text = DRAFT_NO_DEADLINE

    attachments_count = _attachments_count(item)
    lines = [
        EDIT_MENU_HEADER,
        _scope_label(item),
        f"Предмет: {_escape(subject) if subject else DRAFT_NO_SUBJECT}",
        f"Задание: {_escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))}",
        f"Срок: {deadline_text}",
        f"Вложения: {attachments_count}/{MAX_HOMEWORK_ATTACHMENTS}",
    ]

    homework_id = item["id"]
    rows = [
        [
            InlineKeyboardButton(
                text=EDIT_SUBJECT_BUTTON_TEXT,
                callback_data=f"{EDIT_SUBJECT_CALLBACK_PREFIX}{homework_id}",
            ),
            InlineKeyboardButton(
                text=EDIT_DESCRIPTION_BUTTON_TEXT,
                callback_data=f"{EDIT_DESCRIPTION_CALLBACK_PREFIX}{homework_id}",
            ),
        ],
        [
            InlineKeyboardButton(
                text=EDIT_DEADLINE_BUTTON_TEXT,
                callback_data=f"{EDIT_DEADLINE_CALLBACK_PREFIX}{homework_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=EDIT_ATTACHMENTS_BUTTON_TEMPLATE.format(
                    count=attachments_count, limit=MAX_HOMEWORK_ATTACHMENTS
                ),
                callback_data=f"{EDIT_ATTACHMENTS_CALLBACK_PREFIX}{homework_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=EDIT_BACK_BUTTON_TEXT,
                callback_data=EDIT_BACK_CALLBACK,
            )
        ],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def format_homework_deadline_menu(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Подменю «Срок»: по расписанию, без срока или своя дата."""
    deadline = format_deadline(item.get("deadline"))
    current = deadline if deadline is not None else DRAFT_NO_DEADLINE
    lines = [EDIT_DEADLINE_MENU_HEADER, f"Сейчас: {current}"]
    homework_id = item["id"]
    rows = [
        [
            InlineKeyboardButton(
                text=EDIT_DEADLINE_SCHEDULE_BUTTON_TEXT,
                callback_data=(
                    f"{EDIT_DEADLINE_SCHEDULE_CALLBACK_PREFIX}{homework_id}"
                ),
            )
        ],
        [
            InlineKeyboardButton(
                text=EDIT_DEADLINE_NONE_BUTTON_TEXT,
                callback_data=f"{EDIT_DEADLINE_NONE_CALLBACK_PREFIX}{homework_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=EDIT_DEADLINE_INPUT_BUTTON_TEXT,
                callback_data=f"{EDIT_DEADLINE_INPUT_CALLBACK_PREFIX}{homework_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=EDIT_BACK_BUTTON_TEXT,
                callback_data=f"{EDIT_CALLBACK_PREFIX}{homework_id}",
            )
        ],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _attachment_label(attachment: dict, number: int) -> str:
    """Имя вложения: бэкенд не хранит клиентское имя, поэтому «Вложение N»."""
    return EDIT_ATTACHMENT_NAME_TEMPLATE.format(number=number)


def format_homework_attachments_screen(
    item: dict,
    *,
    back_callback: str | None = None,
    delete_callback_prefix: str = EDIT_ATTACHMENT_DELETE_CALLBACK_PREFIX,
    add_callback_prefix: str = EDIT_ATTACHMENT_ADD_CALLBACK_PREFIX,
    context: str | None = None,
    can_edit: bool | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Экран вложений: список файлов и кнопки удаления/добавления.

    `back_callback` — куда вернуть «◀️ Назад»: по умолчанию в меню правки
    (прежний edit-flow), из карточки передаётся callback карточки.
    `delete_callback_prefix` позволяет использовать отдельный набор callback
    для карточки, не ломая старые `hw_ed_att_del:*`.
    `context` — хвост `<archive>:<sort>:<page>:<source>`: без него добавление
    и удаление из карточки теряли бы контекст списка (Шаг 29.15).
    """
    homework_id = item["id"]
    attachments = list(item.get("attachments") or [])
    editable = item.get("can_edit", False) if can_edit is None else can_edit
    lines = [
        f"<b>{HOMEWORK_FILES_HEADER}</b>",
        f"Файлов: {len(attachments)}/{MAX_HOMEWORK_ATTACHMENTS}",
    ]
    if not attachments:
        lines.append(EMPTY_FILES_TEXT)
    else:
        lines.extend(
            _escape(format_attachment_line(number, attachment))
            for number, attachment in enumerate(attachments, start=1)
        )
        if editable:
            lines.append("")
            lines.append(HOMEWORK_FILES_DELETE_HINT)

    rows: list[list[InlineKeyboardButton]] = []
    context_suffix = f":{context}" if context else ""
    if editable:
        delete_buttons = [
            InlineKeyboardButton(
                text=EDIT_ATTACHMENT_DELETE_BUTTON_TEMPLATE.format(
                    name=_truncate(
                        _attachment_label(attachment, number),
                        EDIT_ATTACHMENT_BUTTON_NAME_LIMIT,
                    )
                ),
                callback_data=(
                    f"{delete_callback_prefix}{homework_id}:{attachment['id']}"
                    f"{context_suffix}"
                ),
            )
            for number, attachment in enumerate(attachments, start=1)
        ]
        # По два файла в ряд: экран не разрастается в длинную лесенку.
        for index in range(0, len(delete_buttons), 2):
            rows.append(delete_buttons[index : index + 2])

        if len(attachments) < MAX_HOMEWORK_ATTACHMENTS:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=BTN_ADD_FILE,
                        callback_data=(
                            f"{add_callback_prefix}{homework_id}"
                            f"{context_suffix}"
                        ),
                    )
                ]
            )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_BACK,
                callback_data=back_callback or f"{EDIT_CALLBACK_PREFIX}{homework_id}",
            )
        ]
    )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def format_homework_card(
    item: dict,
    telegram_user_id: int,
    today: date | None = None,
    *,
    archive: bool = False,
    sort_by: str = SORT_BY_DEADLINE,
    page: int = 0,
    source: str = "list",
) -> tuple[str, InlineKeyboardMarkup]:
    """Общая карточка задания: поля + действия, одинаковые с VK.

    Контекст (`archive`, `sort_by`, `page`, `source`) кладётся в callback
    действий, чтобы «Назад» и переключение статуса вернули пользователя в тот
    же список — с тем же фильтром, сортировкой и страницей (раздел 7.2).
    """
    reference_date = today or date.today()
    subject = item.get("subject")
    description = item.get("description") or ""
    deadline_date = _deadline_as_date(item.get("deadline"))
    if deadline_date is None:
        deadline_text = HOMEWORK_NO_DEADLINE_TEXT
    else:
        deadline_text = _format_deadline_with_year(deadline_date)
        if item.get("deadline_from_schedule"):
            deadline_text += DRAFT_DEADLINE_FROM_SCHEDULE_SUFFIX
        if (
            not _item_completed(item, telegram_user_id)
            and deadline_date < reference_date
        ):
            deadline_text += HOMEWORK_OVERDUE_TEXT

    completed = _item_completed(item, telegram_user_id)
    attachments = list(item.get("attachments") or [])
    scope_text = (
        HOMEWORK_SCOPE_PERSONAL_TEXT
        if item.get("is_personal")
        else HOMEWORK_SCOPE_GROUP_TEXT
    )
    lines = [
        f"<b>{HOMEWORK_CARD_HEADER}</b>",
        f"Предмет: {_escape(subject) if subject else HOMEWORK_NO_SUBJECT_TEXT}",
        f"Описание: {_escape(description)}",
        f"Срок: {_escape(deadline_text)}",
        f"Область: {scope_text}",
        f"Статус: {HOMEWORK_STATUS_DONE_TEXT if completed else HOMEWORK_STATUS_PENDING_TEXT}",
        f"Вложения: {len(attachments)}/{MAX_HOMEWORK_ATTACHMENTS}",
    ]
    if attachments:
        lines.append("")
        lines.append(f"Вложения ({len(attachments)}):")
        lines.extend(
            _escape(format_attachment_line(number, attachment))
            for number, attachment in enumerate(attachments, start=1)
        )

    homework_id = item["id"]
    context = _context_suffix(
        (archive, sort_by), page=page, source=source
    )
    rows = [
        [
            InlineKeyboardButton(
                text=BTN_UNMARK if completed else BTN_MARK_DONE,
                callback_data=f"{CARD_TOGGLE_CALLBACK_PREFIX}{homework_id}:{context}",
            )
        ]
    ]
    editable = bool(item.get("can_edit"))
    secondary = [
        InlineKeyboardButton(
            text=BTN_FILES,
            callback_data=f"{ATTACHMENT_FILES_CALLBACK_PREFIX}{homework_id}:{context}",
        )
    ]
    if editable:
        secondary.append(
            InlineKeyboardButton(
                text=BTN_EDIT,
                callback_data=f"{EDIT_CALLBACK_PREFIX}{homework_id}",
            )
        )
    rows.append(secondary)

    trailing = []
    if editable:
        trailing.append(
            InlineKeyboardButton(
                text=BTN_DELETE,
                callback_data=f"{DELETE_CALLBACK_PREFIX}{homework_id}:{context}",
            )
        )
    trailing.append(
        InlineKeyboardButton(
            text=BTN_BACK,
            callback_data=f"{CARD_BACK_CALLBACK_PREFIX}{context}",
        )
    )
    rows.append(trailing)

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _item_completed(item: dict, telegram_user_id: int) -> bool:
    """Статус задания для пользователя: флаг `completed` важнее списка."""
    completed = item.get("completed")
    if isinstance(completed, bool):
        return completed
    return telegram_user_id in (item.get("completed_by") or [])


def _format_deadline_with_year(value: date) -> str:
    """Срок в карточке: день.месяц.год (в списке достаточно дня и месяца)."""
    return value.strftime("%d.%m.%Y")


def format_homework_delete_confirm(
    item: dict,
    context: str = "",
) -> tuple[str, InlineKeyboardMarkup]:
    """Подтверждение удаления: описание задания и две кнопки.

    `context` — хвост `<archive>:<sort>:<page>:<source>`; по нему «Отмена»
    возвращает в карточку из того же списка. Без контекста (старый edit-flow)
    отмена ведёт обратно в меню правки.
    """
    description = item.get("description") or ""
    lines = [
        EDIT_DELETE_CONFIRM_HEADER,
        f"«{_escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))}»",
    ]
    if EDIT_DELETE_CONFIRM_HINT:
        lines.append(EDIT_DELETE_CONFIRM_HINT)
    homework_id = item["id"]
    suffix = f":{context}" if context else ""
    rows = [
        [
            InlineKeyboardButton(
                text=EDIT_DELETE_CONFIRM_BUTTON_TEXT,
                callback_data=(
                    f"{DELETE_CONFIRM_CALLBACK_PREFIX}{homework_id}{suffix}"
                ),
            )
        ],
        [
            InlineKeyboardButton(
                text=BTN_CANCEL,
                callback_data=(
                    f"{DELETE_CANCEL_CALLBACK_PREFIX}{homework_id}{suffix}"
                ),
            )
        ],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def edit_cancel_keyboard(homework_id: int) -> InlineKeyboardMarkup:
    """Одна кнопка «Отмена» для шагов ввода текста/файла."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=EDIT_CANCEL_BUTTON_TEXT,
                    callback_data=f"{EDIT_CANCEL_CALLBACK_PREFIX}{homework_id}",
                )
            ]
        ]
    )


# Форматы ввода срока в боте: «15.12.2026», «15.12» и «2026-12-15».
DEADLINE_INPUT_FORMATS = ("%d.%m.%Y", "%d.%m", "%Y-%m-%d")


def parse_deadline_input(text: str, today: date | None = None) -> date | None:
    """Разобрать введённый срок; непонятное — None (хендлер даст подсказку).

    «ДД.ММ» без года — самая частая запись в чате. Год берём текущий, а если
    такая дата уже прошла — следующий: «15.12» в январе означает будущий
    декабрь, а не прошедший.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    reference = today or date.today()
    for fmt in DEADLINE_INPUT_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if fmt == "%d.%m":
            candidate = parsed.date().replace(year=reference.year)
            if candidate < reference:
                candidate = candidate.replace(year=reference.year + 1)
            return candidate
        return parsed.date()
    return None


def group_invite_link(status: dict, bot_username: str = "") -> str:
    """Ссылка-приглашение: из бэкенда, иначе собрать из username и кода.

    Бэкенд отдаёт готовый `invite_link` (?start=join_<code>). Fallback нужен
    для старых ответов и тестов, где поля ещё нет.
    """
    link = (status.get("invite_link") or "").strip()
    if link:
        return link

    username = (bot_username or "").lstrip("@")
    code = status.get("invite_code")
    if not username or not code:
        return ""
    return f"https://t.me/{username}?start=join_{code}"


def _posting_policy_text(posting_policy: str) -> str:
    """Человеческое описание прав на групповые ДЗ (общее для всех экранов)."""
    if posting_policy == POSTING_POLICY_EVERYONE:
        return "ведут ДЗ все участники"
    return "ДЗ ведёт только владелец"


def format_group_status(status: dict, bot_username: str = "") -> str:
    """Статус группы: роль, политика, код и ссылка-приглашение."""
    role = "владелец" if status["is_owner"] else "участник"
    policy = _posting_policy_text(status["posting_policy"])
    can_post = "да" if status["can_post"] else "нет"
    link = group_invite_link(status, bot_username)

    lines = [
        "Ваша группа",
        f"Код приглашения: <code>{_escape(str(status['invite_code']))}</code>",
        f"Ваша роль: {role}",
        f"Права на ДЗ: {policy}",
        f"Можете вести ДЗ группы: {can_post}",
    ]
    if link:
        lines.append(f"Ссылка-приглашение: {link}")
    return "\n".join(lines)


def format_group_qr_caption(status: dict, bot_username: str = "") -> str:
    """Подпись к PNG с QR-кодом приглашения."""
    link = group_invite_link(status, bot_username)
    return (
        "📱 QR-код приглашения\n"
        f"Код: <code>{_escape(str(status['invite_code']))}</code>\n"
        f"{link}"
    )


def _member_target(member: dict) -> tuple[str, int] | None:
    """Платформа и id участника для callback-кнопок (Telegram приоритетнее)."""
    if member.get("telegram_user_id") is not None:
        return "t", int(member["telegram_user_id"])
    if member.get("vk_user_id") is not None:
        return "v", int(member["vk_user_id"])
    return None


def format_members(
    members: list[dict],
    posting_policy: str | None = None,
    limit: int | None = None,
    *,
    is_owner: bool = False,
    page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    """Состав группы; владельцу — кнопки прав и удаления на каждого участника.

    Участнику экран остаётся информационным: роли и честные подписи
    («ведёт ДЗ группы» / «только чтение»). Постранично по 4 человека только
    для владельца: на каждого нужна пара кнопок, иначе экран превращается в
    стену.
    """
    from bot.keyboards import group_back_keyboard

    page_size = GROUP_SETTINGS_PAGE_SIZE
    total = len(members)
    pages = max(1, (total + page_size - 1) // page_size) if is_owner else 1
    page = max(0, min(int(page), pages - 1))
    start = page * page_size if is_owner else 0
    end = min(start + page_size, total) if is_owner else total
    page_members = members[start:end]

    lines: list[str] = [f"<b>{MEMBER_LIST_HEADER}</b>"]
    if not members:
        lines.append("В группе пока только вы.")
    elif is_owner and pages > 1:
        lines.append(f"<b>Участники ({start + 1}–{end} из {total}):</b>")
    for number, member in enumerate(page_members, start=start + 1):
        name = format_member_name(member, escape_html=True)
        lines.append(f"{number}. {name} — {_member_role_mark(member)}")
    if is_owner:
        lines.extend(
            [
                "",
                "✅/🚫 — выдать или забрать право вести ДЗ группы, "
                "🗑 — удалить участника.",
            ]
        )

    rows: list[list[InlineKeyboardButton]] = []
    if is_owner:
        for member in page_members:
            if member.get("is_owner"):
                continue
            target = _member_target(member)
            if target is None:
                continue
            platform, user_id = target
            can_post = bool(member.get("can_post"))
            marker = "✅" if can_post else "🚫"
            button_name = _truncate(
                format_member_name(member), MEMBER_NAME_BUTTON_LIMIT
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"{marker} {button_name}",
                        callback_data=(
                            f"mperm:{platform}:{user_id}:"
                            f"{0 if can_post else 1}:{page}"
                        ),
                    ),
                    InlineKeyboardButton(
                        text="🗑 Удалить",
                        callback_data=f"mkick:{platform}:{user_id}:{page}",
                    ),
                ]
            )
        if pages > 1:
            nav: list[InlineKeyboardButton] = []
            if page > 0:
                nav.append(
                    InlineKeyboardButton(
                        text="◀",
                        callback_data=f"grp:members:{page - 1}",
                    )
                )
            if page + 1 < pages:
                nav.append(
                    InlineKeyboardButton(
                        text="▶",
                        callback_data=f"grp:members:{page + 1}",
                    )
                )
            rows.append(nav)
    rows.append(list(group_back_keyboard().inline_keyboard[0]))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def format_owner_selection(
    members: list[dict], page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    """Выбор участника, которому передаётся владение группой."""
    candidates = [member for member in members if not member.get("is_owner")]
    page_size = GROUP_SETTINGS_PAGE_SIZE
    pages = max(1, (len(candidates) + page_size - 1) // page_size)
    page = max(0, min(int(page), pages - 1))
    start = page * page_size
    page_members = candidates[start : start + page_size]

    lines = [
        "👑 <b>Передача владения</b>",
        "Выберите участника — он станет владельцем группы, а вы обычным "
        "участником.",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for member in page_members:
        target = _member_target(member)
        if target is None:
            continue
        platform, user_id = target
        button_name = _truncate(format_member_name(member), MEMBER_NAME_BUTTON_LIMIT)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"👑 {button_name}",
                    callback_data=f"sowner:pick:{platform}:{user_id}:{page}",
                )
            ]
        )
    if not candidates:
        lines.append("В группе нет других участников.")
    if pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    text="◀",
                    callback_data=f"sowner:list:{page - 1}",
                )
            )
        if page + 1 < pages:
            nav.append(
                InlineKeyboardButton(
                    text="▶",
                    callback_data=f"sowner:list:{page + 1}",
                )
            )
        rows.append(nav)
    rows.append(
        [
            InlineKeyboardButton(
                text="◀️ Назад",
                callback_data="grp:settings:0",
            )
        ]
    )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def format_owner_confirmation(member: dict, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    """Подтверждение передачи владения выбранному участнику."""
    name = format_member_name(member, escape_html=True)
    text = (
        f"Передать владение группой участнику {name}?\n\n"
        "Вы станете обычным участником и потеряете управление группой."
    )
    target = _member_target(member)
    rows: list[list[InlineKeyboardButton]] = []
    if target is not None:
        platform, user_id = target
        rows.append(
            [
                InlineKeyboardButton(
                    text="👑 Передать",
                    callback_data=f"sowner:yes:{platform}:{user_id}:{page}",
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data=f"sowner:list:{page}",
                ),
            ]
        )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def format_member_name(member: dict, *, escape_html: bool = False) -> str:
    """Человекочитаемое имя участника: `Иван (@ivan)`, `@ivan` или `ID N`.

    Основные поля — `first_name` и `username` из Telegram (без ведущего `@`).
    `full_name` оставлен как legacy-фолбэк для старых записей: он есть у
    пользователей, зарегистрированных до Шага 25.1. Если нет ничего —
    `ID <telegram_user_id>`, чтобы строка не была пустой.
    """
    first_name = (member.get("first_name") or "").strip()
    username = (member.get("username") or "").strip().lstrip("@")
    if escape_html:
        first_name = _escape(first_name) if first_name else ""
        username = _escape(username) if username else ""

    if first_name and username:
        return f"{first_name} (@{username})"
    if first_name:
        return first_name
    if username:
        return f"@{username}"

    legacy_name = (member.get("full_name") or "").strip()
    if legacy_name:
        return _escape(legacy_name) if escape_html else legacy_name
    return f"ID {member.get('telegram_user_id')}"


def _member_role_mark(member: dict) -> str:
    """Пометка роли в объединённом экране группы (Шаг 19)."""
    if member.get("is_owner"):
        return GROUP_ROLE_OWNER
    if member.get("can_post"):
        return GROUP_ROLE_CAN_POST
    return GROUP_ROLE_MEMBER


def format_group_screen(
    status: dict,
    members: list[dict],
    bot_username: str = "",
    limit: int | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Карточка группы — корневой экран без «Назад» (Шаг 29.3).

    Показывает название, роль, число участников, политику и приглашение.
    Полный состав живёт на отдельном экране `group.members`.
    """
    from bot.keyboards import group_screen_keyboard

    link = group_invite_link(status, bot_username)
    name = (status.get("name") or "").strip() or GROUP_NAME_FALLBACK
    role = "владелец" if status.get("is_owner") else "участник"
    lines = [
        GROUP_SCREEN_HEADER,
        f"Название: {_escape(name)}",
        f"Ваша роль: {role}",
        f"Участников: {len(members)}",
        f"Права на ДЗ: {_posting_policy_text(status.get('posting_policy', ''))}",
        f"Код приглашения: <code>{_escape(str(status.get('invite_code', '')))}</code>",
    ]
    if link:
        lines.append(f"Ссылка-приглашение: {link}")

    return "\n".join(lines), group_screen_keyboard(
        is_owner=bool(status.get("is_owner"))
    )


def format_leave_confirmation(status: dict) -> str:
    """Текст модального подтверждения выхода; владельцу — честное предупреждение."""
    lines = [LEAVE_CONFIRM_TEXT]
    if status.get("is_owner"):
        lines.extend(["", LEAVE_OWNER_WARNING])
    return "\n".join(lines)


def _group_settings_page(
    members: list[dict], page: int
) -> tuple[list[dict], int, int, int, int]:
    """Срез состава для настроек: 4 участника на страницу."""
    total = len(members)
    pages = max(1, (total + GROUP_SETTINGS_PAGE_SIZE - 1) // GROUP_SETTINGS_PAGE_SIZE)
    page = max(0, min(int(page), pages - 1))
    start = page * GROUP_SETTINGS_PAGE_SIZE
    end = min(start + GROUP_SETTINGS_PAGE_SIZE, total)
    return members[start:end], page, pages, start, end


def format_group_settings(
    members: list[dict],
    posting_policy: str,
    page: int = 0,
    limit: int | None = None,
) -> tuple[str, InlineKeyboardMarkup, int, int]:
    """Экран «⚙️ Настройки группы»: массовые права, передача владения и выход.

    Права каждого участника и кик живут на экране «Участники»: там на каждого
    есть своя пара кнопок. Здесь — только действия над всей группой.
    """
    total = len(members)
    can_post_count = sum(
        1
        for member in members
        if member.get("is_owner") or member.get("can_post")
    )
    all_have = total > 0 and can_post_count == total
    new_members = (
        "✏️ ведут ДЗ группы"
        if posting_policy == POSTING_POLICY_EVERYONE
        else "👀 только чтение"
    )

    lines = [
        GROUP_SETTINGS_HEADER,
        GROUP_SETTINGS_HINT,
        "",
        f"Ведут ДЗ группы: {can_post_count} из {total}",
        f"Новые участники: {new_members}",
        "",
        "Передача владения доступна только владельцу; после неё он станет "
        "обычным участником.",
    ]

    rows: list[list[InlineKeyboardButton]] = []
    if all_have:
        mass_text = "🚫 Забрать права у всех"
        mass_policy = POSTING_POLICY_OWNER_ONLY
    else:
        mass_text = "✅ Выдать права всем"
        mass_policy = POSTING_POLICY_EVERYONE
    rows.append(
        [
            InlineKeyboardButton(
                text=mass_text,
                callback_data=f"spolicy:{mass_policy}:0",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="👑 Передать владение",
                callback_data="sowner:list:0",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="🚪 Выйти из группы",
                callback_data="grp:leave",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="◀️ Назад",
                callback_data="grp:back",
            )
        ]
    )

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows), 0, 1


def _weekday_name(weekday: object) -> str:
    """Полное название дня недели; неожиданное значение — как есть."""
    if isinstance(weekday, int) and 0 <= weekday < len(WEEKDAY_NAMES):
        return WEEKDAY_NAMES[weekday]
    return str(weekday)


def _short_date(value: date) -> str:
    """Дата «дд.мм» для заголовков недели и дней."""
    return f"{value.day:02d}.{value.month:02d}"


SCHEDULE_PARITY_WEEK_LABELS = {
    PARITY_ODD: "нечётная",
    PARITY_EVEN: "чётная",
}


def normalize_schedule_view(view: str | None) -> str:
    """Привести вкладку просмотра к одной из четырёх (алиас `week` → this_week)."""
    return SCHEDULE_NAV_ALIASES.get(view or "", view or "")


def _scope_line(scope: str) -> str:
    """Подпись выбранной области просмотра (раздел 6.2 UX-контракта)."""
    return f"Показываю: {BTN_SCOPE_PERSONAL if scope == 'personal' else BTN_SCOPE_GROUP}"


def _current_week_bounds(today: date) -> tuple[date, date]:
    """Пн–Вс идущей недели: период для подписи чётности."""
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=6)


def _parity_period_line(prefix: str, parity: str, start: date, end: date) -> str:
    """«Текущая неделя: чётная (09.12–15.12)» — чётность всегда с периодом."""
    word = SCHEDULE_PARITY_WEEK_LABELS.get(parity, parity)
    return f"{prefix}: {word} ({_short_date(start)}–{_short_date(end)})"


def _subject_key(value: object) -> str:
    """Ключ сопоставления предметов: регистр и лишние пробелы не важны."""
    return str(value or "").strip().casefold()


def _slot_label(entry: dict) -> str:
    """Подпись пары в тексте: «1. Математика» или «• Математика».

    В чат бота выводим только номер пары и предмет: время, аудитория и
    преподаватель живут в Mini App, а в сообщении только зашумили бы список.
    """
    subject = _escape(str(entry.get("subject") or ""))
    number = entry.get("lesson_number")
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        return f"{number}. {subject}"
    return f"{SCHEDULE_SLOT_BULLET} {subject}"


def _group_by_weekday(entries: list[dict]) -> list[tuple[object, list[dict]]]:
    """Сгруппировать слоты по дню недели в порядке 0..6.

    Бэкенд уже отдаёт расписание отсортированным (`weekday → id`), но
    сортировка здесь делает функцию независимой от порядка входа; внутри дня
    сохраняется порядок прихода (то есть порядок добавления слотов).
    """
    groups: dict[object, list[dict]] = {}
    for entry in entries:
        groups.setdefault(entry.get("weekday"), []).append(entry)

    def sort_key(weekday: object) -> tuple[int, str]:
        # Неделя идёт 0..6; всё неизвестное (битые данные) уезжает в конец.
        if isinstance(weekday, int) and 0 <= weekday <= 6:
            return (0, f"{weekday:02d}")
        return (1, str(weekday))

    return [(weekday, groups[weekday]) for weekday in sorted(groups, key=sort_key)]


def _week_type_suffix(entry: dict) -> str:
    """Пометка мигающего слота: « (нечёт)» / « (чёт)», для `every` — пусто.

    Отсутствие `week_type` в ответе трактуется как `every`: так вёл себя
    контракт до Шага 13.2, и такие ответы не должны печатать пометку.
    """
    week_type = entry.get("week_type") or WEEK_TYPE_EVERY
    return WEEK_TYPE_SUFFIXES.get(week_type, "")


def has_parity_entries(entries: list[dict]) -> bool:
    """Есть ли в расписании слоты, привязанные к чётности недели."""
    return any(
        (entry.get("week_type") or WEEK_TYPE_EVERY) in WEEK_TYPE_SUFFIXES
        for entry in entries
    )


def _parity_for_date(
    target_date: date, today: date, current_week_parity: str | None
) -> str | None:
    """Чётность недели целевой даты относительно идущей недели.

    Считается по понедельникам: неделя — это отрезок Пн..Вс, поэтому переход
    «воскресенье → понедельник» даёт разницу ровно в одну неделю и инвертирует
    чётность (важно для вкладки «Завтра»). Без известной чётности текущей
    недели вернуть нечего — None.
    """
    if current_week_parity not in (PARITY_ODD, PARITY_EVEN):
        return None
    target_monday = target_date - timedelta(days=target_date.weekday())
    today_monday = today - timedelta(days=today.weekday())
    weeks = (target_monday - today_monday).days // 7
    if weeks % 2 == 0:
        return current_week_parity
    return PARITY_EVEN if current_week_parity == PARITY_ODD else PARITY_ODD


def _entry_applies_to_day(
    entry: dict, target_date: date, day_parity: str | None, schedule_mode: str
) -> bool:
    """Показывать ли слот в этот день: совпадает день и тип недели.

    В режиме одной недели `odd`/`even`-слоты не действуют (они не участвуют и
    в расчёте сроков), поэтому на просмотре остаются только `every`.
    """
    if entry.get("weekday") != target_date.weekday():
        return False
    week_type = entry.get("week_type") or WEEK_TYPE_EVERY
    if schedule_mode != SCHEDULE_MODE_BIWEEKLY:
        return week_type == WEEK_TYPE_EVERY
    return week_type == WEEK_TYPE_EVERY or week_type == day_parity


def _homework_day_line(
    item: dict, telegram_user_id: int, prefix: str, *, with_subject: bool
) -> str:
    """Строка задания под парой или в блоке «Вне пар»."""
    description = item.get("description") or ""
    if with_subject:
        subject = item.get("subject")
        description = f"[{subject}] {description}".strip() if subject else description
    text = (
        _escape(_truncate(description, DESCRIPTION_TEXT_LIMIT))
        if description
        else SCHEDULE_NO_DESCRIPTION
    )
    line = f"{prefix}{text}"
    if telegram_user_id in (item.get("completed_by") or []):
        line += " ✅"
    attachments_count = len(item.get("attachments") or [])
    if attachments_count:
        line += ATTACHMENT_MARK_TEMPLATE.format(count=attachments_count)
    if item.get("is_personal"):
        # В расписании места мало: только замок (Шаг 23.2).
        line += f" {PERSONAL_MARK_COMPACT}"
    return line


def format_schedule_empty(
    is_owner: bool,
    *,
    view: str = SCHEDULE_NAV_TODAY,
    scope: str = "group",
    has_group: bool = False,
    has_personal: bool = False,
) -> tuple[str, InlineKeyboardMarkup]:
    """Пустая область просмотра: «Расписание не настроено.» (раздел 6.4).

    Экран остаётся root-экраном расписания: вкладки и переключатель области
    доступны, «Настроить» ведёт в `schedule.manage`. Для личной области, пока
    она пуста, предлагаем скопировать общее расписание или создать своё.
    `is_owner` оставлен для совместимости: общее расписание видят все.
    """
    from bot.keyboards import schedule_empty_keyboard

    lines = [SCHEDULE_VIEW_TITLE, _scope_line(scope), "", SCHEDULE_NOT_CONFIGURED_TEXT]
    if scope == "personal":
        lines.append(
            "Скопируйте общее расписание или создайте своё."
            if has_group
            else "Создайте своё расписание."
        )
    return "\n".join(lines), schedule_empty_keyboard(
        view,
        scope,
        has_group=has_group,
        has_personal=has_personal,
    )


def day_entries_for_date(
    entries: list[dict],
    *,
    target_date: date,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
    today: date | None = None,
) -> list[dict]:
    """Пары, действующие в конкретный день (с учётом чётности недели)."""
    reference_today = today or date.today()
    day_parity = _parity_for_date(
        target_date, reference_today, current_week_parity
    )
    return [
        entry
        for entry in entries
        if _entry_applies_to_day(entry, target_date, day_parity, schedule_mode)
    ]


def page_count(total: int, page_size: int | None) -> int:
    """Сколько страниц нужно для `total` строк при размере `page_size`."""
    if not page_size or page_size <= 0:
        return 1
    return max(1, (total + page_size - 1) // page_size)


def _page_bounds(
    total: int, page: int, page_size: int | None
) -> tuple[int, int, int, int]:
    """`(start, end, page, total_pages)` с зажимом страницы в допустимые."""
    pages = page_count(total, page_size)
    page = max(1, min(page, pages))
    if not page_size or page_size <= 0:
        return 0, total, page, pages
    start = (page - 1) * page_size
    return start, min(total, start + page_size), page, pages


def format_schedule_day(
    entries: list[dict],
    homework_items: list[dict],
    telegram_user_id: int,
    *,
    target_date: date,
    view_mode: str,
    is_personal: bool,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
    today: date | None = None,
    page: int = 1,
    page_size: int | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Один день расписания с привязанными к парами заданиями.

    `entries` — слоты действующего расписания (`scope="effective"`),
    `homework_items` — актуальные задания группы. Задание крепится под парой
    по имени предмета (`strip().casefold()`), если его срок приходится ровно
    на `target_date`.

    Если в дне 2+ пары одного предмета, задание показывается ТОЛЬКО под
    последней из них: дублировать его под каждой парой — шум, а вешать над
    следующим предметом — путать.

    Задания без пары в этот день (или без предмета) уходят в блок «Вне пар»,
    чтобы они не пропали с экрана вовсе. Клавиатура — только навигация:
    четыре вкладки периода и «Настроить», без удаления слотов.
    """
    from bot.keyboards import schedule_nav_keyboard

    reference_today = today or date.today()
    day_entries = day_entries_for_date(
        entries,
        target_date=target_date,
        schedule_mode=schedule_mode,
        current_week_parity=current_week_parity,
        today=reference_today,
    )
    day_parity = _parity_for_date(
        target_date, reference_today, current_week_parity
    )
    day_homework = [
        item
        for item in homework_items
        if _deadline_as_date(item.get("deadline")) == target_date
    ]
    start, end, page, pages = _page_bounds(
        len(day_entries), page, page_size
    )
    page_entries = day_entries[start:end]

    scope = "personal" if is_personal else "group"
    lines = [
        f"📅 <b>{_weekday_name(target_date.weekday())}, "
        f"{_short_date(target_date)}</b>",
        _scope_line(scope),
    ]
    if schedule_mode == SCHEDULE_MODE_BIWEEKLY and day_parity is not None:
        target_monday = target_date - timedelta(days=target_date.weekday())
        current_monday, _ = _current_week_bounds(reference_today)
        if target_monday == current_monday:
            prefix = "Текущая неделя"
        elif target_monday == current_monday + timedelta(days=7):
            prefix = "Следующая неделя"
        else:
            prefix = "Неделя"
        lines.append(
            _parity_period_line(
                prefix,
                day_parity,
                target_monday,
                target_monday + timedelta(days=6),
            )
        )

    # Индекс последней пары каждого предмета в дне: только к ней крепим ДЗ.
    last_subject_index: dict[str, int] = {}
    for index, entry in enumerate(day_entries):
        subject_key = _subject_key(entry.get("subject"))
        if subject_key:
            last_subject_index[subject_key] = index

    # Задание, у которого в дне есть пара, крепится к последней паре предмета;
    # остальные уходят в «Вне пар» и показываются один раз — на последней
    # странице, чтобы пагинация не дублировала их.
    subject_homework: dict[int, list[dict]] = {}
    outside: list[dict] = []
    for item in day_homework:
        subject_key = _subject_key(item.get("subject"))
        index = last_subject_index.get(subject_key) if subject_key else None
        if index is None:
            outside.append(item)
        else:
            subject_homework.setdefault(index, []).append(item)

    if page_entries:
        lines.append("")
        for local_index, entry in enumerate(page_entries):
            global_index = start + local_index
            lines.append(f"<b>{_slot_label(entry)}</b>")
            for item in subject_homework.get(global_index, []):
                lines.append(
                    _homework_day_line(
                        item, telegram_user_id, "└ ", with_subject=False
                    )
                )

    if outside and page == pages:
        lines.append("")
        lines.append(SCHEDULE_OUTSIDE_HEADER)
        for item in outside:
            lines.append(
                _homework_day_line(item, telegram_user_id, "• ", with_subject=True)
            )

    if not day_entries:
        lines.append("")
        lines.append(SCHEDULE_DAY_EMPTY_TEXT)
    elif pages > 1:
        lines.append("")
        lines.append(f"Страница {page} из {pages}")

    return "\n".join(lines), schedule_nav_keyboard(view_mode, scope)


def schedule_scope_line(scope: str) -> str:
    """Строка области расписания: «Показываю: 👥 Общее»."""
    label = (
        SCHEDULE_SCOPE_PERSONAL_LABEL
        if scope == "personal"
        else SCHEDULE_SCOPE_GROUP_LABEL
    )
    return SCHEDULE_SCOPE_LINE_TEMPLATE.format(scope=label)


def schedule_mode_line(
    schedule_mode: str,
    current_week_parity: str | None,
    today: date | None = None,
) -> str:
    """Короткая строка режима недели и текущей чётности.

    В режиме двух недель чётность всегда подписана датами Пн–Вс: одного
    слова «чётная» контракту недостаточно (раздел 6.1).
    """
    if schedule_mode != SCHEDULE_MODE_BIWEEKLY:
        return SCHEDULE_MODE_WEEKLY_LINE
    parity = (
        SCHEDULE_PARITY_EVEN_TEXT
        if current_week_parity == PARITY_EVEN
        else SCHEDULE_PARITY_ODD_TEXT
    )
    start, end = _current_week_bounds(today or date.today())
    return SCHEDULE_MODE_BIWEEKLY_LINE_TEMPLATE.format(
        parity=parity,
        start=_short_date(start),
        end=_short_date(end),
    )


def format_schedule_mode_menu(
    schedule_mode: str,
    current_week_parity: str | None,
    *,
    today: date | None = None,
) -> str:
    """Текст выбора режима недели (промежуточный шаг `schedule.manage`)."""
    return SCHEDULE_MODE_MENU_TEMPLATE.format(
        current=schedule_mode_line(schedule_mode, current_week_parity, today)
    )


def format_schedule_parity_prompt(current_week_parity: str | None) -> str:
    """Вопрос о текущей чётности; сохранённое значение показываем явно."""
    if current_week_parity in SCHEDULE_PARITY_WEEK_LABELS:
        return "\n".join(
            (
                SCHEDULE_PARITY_PROMPT_TEXT,
                SCHEDULE_PARITY_CURRENT_TEMPLATE.format(
                    parity=SCHEDULE_PARITY_WEEK_LABELS[current_week_parity]
                ),
            )
        )
    return SCHEDULE_PARITY_PROMPT_TEXT


def format_schedule_manage_text(
    scope: str,
    *,
    schedule_mode: str,
    current_week_parity: str | None,
    has_group: bool,
    has_personal: bool,
    today: date | None = None,
) -> str:
    """Текст `schedule.manage`: область, режим и краткое описание."""
    if scope == "personal":
        lines = ["⚙️ <b>Личное расписание</b>"]
    else:
        lines = ["⚙️ <b>Общее расписание</b>"]
    lines.append(schedule_scope_line(scope))
    lines.append(schedule_mode_line(schedule_mode, current_week_parity, today))
    lines.append("")
    if scope == "personal":
        lines.append(
            "Личные пары перекрывают общее: сроки заданий считаются по ним."
        )
        if has_personal:
            lines.append(
                "Чтобы скопировать общее расписание, сначала сбросьте личное."
            )
        else:
            lines.append("Своего расписания пока нет.")
            if has_group:
                lines.append(
                    "Можно скопировать пары группы и потом поправить под себя."
                )
    else:
        lines.append("Эти пары видят все участники группы.")
        if schedule_mode != SCHEDULE_MODE_BIWEEKLY:
            lines.append(SCHEDULE_WEEKLY_KEEPS_PARITY_HINT)
    return "\n".join(lines)


def _day_entry_sort_key(entry: dict) -> tuple[int, str, int]:
    """Порядок пар в дне: номер пары, затем предмет, затем id."""
    number = entry.get("lesson_number")
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        key = number
    else:
        key = 10**6
    return (key, str(entry.get("subject") or "").casefold(), int(entry.get("id") or 0))


def _day_edit_groups(
    day_entries: list[dict], schedule_mode: str
) -> list[tuple[str, str, list[dict]]]:
    """Группы пар дня в порядке «каждую / чётная / нечётная»."""
    if schedule_mode != SCHEDULE_MODE_BIWEEKLY:
        return []
    return [
        (
            week_type,
            header,
            [
                entry
                for entry in day_entries
                if (entry.get("week_type") or WEEK_TYPE_EVERY) == week_type
            ],
        )
        for week_type, header in (
            (WEEK_TYPE_EVERY, SCHEDULE_WEEK_EVERY_HEADER),
            (WEEK_TYPE_EVEN, SCHEDULE_WEEK_EVEN_HEADER),
            (WEEK_TYPE_ODD, SCHEDULE_WEEK_ODD_HEADER),
        )
    ]


def format_schedule_day_edit_view(
    entries: list[dict],
    *,
    weekday: int,
    scope: str,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    page: int = 0,
    page_size: int | None = None,
) -> tuple[str, list[dict], int, int]:
    """Текст `schedule.edit.day` и видимые пары для клавиатуры.

    В режиме двух недель пары группируются: «Каждую неделю», «Чётная неделя»,
    «Нечётная неделя». Пустая группа подписана «Пар нет.», а день без пар —
    «Занятия не проводятся.». `page_size=None` отдаёт все пары (Telegram),
    число — страницу VK.
    """
    day_entries = sorted(
        [entry for entry in entries if entry.get("weekday") == weekday],
        key=_day_entry_sort_key,
    )
    groups = _day_edit_groups(day_entries, schedule_mode)
    if groups:
        ordered = [entry for _, _, block in groups for entry in block]
    else:
        ordered = list(day_entries)

    if page_size:
        pages = max(1, (len(ordered) + page_size - 1) // page_size)
        page = max(0, min(page, pages - 1))
        visible = ordered[page * page_size : (page + 1) * page_size]
    else:
        pages = 1
        page = 0
        visible = ordered

    lines = [f"✏️ <b>{_weekday_name(weekday)}</b>", schedule_scope_line(scope)]
    if not day_entries:
        lines.append("")
        lines.append(SCHEDULE_NO_LESSONS_TEXT)
    elif groups:
        for _, header, block in groups:
            block_visible = [entry for entry in visible if entry in block]
            if block_visible:
                lines.append("")
                lines.append(f"<b>{header}</b>")
                lines.extend(_slot_label(entry) for entry in block_visible)
            elif not block and page == 0:
                lines.append("")
                lines.append(f"<b>{header}</b>")
                lines.append(SCHEDULE_NO_PARITY_LESSONS_TEXT)
    else:
        lines.append("")
        lines.extend(_slot_label(entry) for entry in visible)

    if pages > 1:
        lines.append("")
        lines.append(f"Страница {page + 1} из {pages}")

    return "\n".join(lines), visible, pages, page


def format_schedule_day_edit(
    entries: list[dict],
    *,
    weekday: int,
    scope: str,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
) -> tuple[str, InlineKeyboardMarkup]:
    """Экран правки одного дня: слоты только этого дня и кнопки действий.

    Удаление доступно лишь для пар выбранного дня. `callback_data` несёт
    область (`group`/`personal`), id слота и день, чтобы после подтверждения
    удаления перерисовать именно этот экран.
    """
    text, day_entries, _, _ = format_schedule_day_edit_view(
        entries, weekday=weekday, scope=scope, schedule_mode=schedule_mode
    )

    rows: list[list[InlineKeyboardButton]] = []
    for entry in day_entries:
        raw_subject = entry.get("subject") or ""
        # В подписи кнопки HTML не экранируем: Telegram не разбирает разметку в
        # тексте инлайн-кнопок.
        label = _truncate(raw_subject, SCHEDULE_SUBJECT_BUTTON_LIMIT)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 {label}{_week_type_suffix(entry)}",
                    callback_data=f"sched_del:{scope}:{entry['id']}:{weekday}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=SCHEDULE_ADD_BUTTON_TEXT,
                callback_data=f"sched_add:{scope}:{weekday}",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_FILL_DAY,
                callback_data=f"sched_fill:{scope}:{weekday}",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=BTN_BACK,
                callback_data=f"sched_cfg:{scope}",
            )
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def format_schedule_delete_confirm(
    base_text: str, *, subject: str
) -> str:
    """Текст подтверждения удаления пары в том же экране дня."""
    return (
        f"{base_text}\n\n"
        f"{SCHEDULE_DELETE_PAIR_CONFIRM_TEMPLATE.format(subject=_escape(subject))}"
    )


def format_schedule_day_fill_preview(
    slots: list[dict],
    *,
    weekday: int,
    scope: str,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
) -> str:
    """Предпросмотр пар, распознанных из текста для одного дня."""
    lines = [
        f"✍️ <b>{_weekday_name(weekday)}</b>",
        schedule_scope_line(scope),
        "",
        SCHEDULE_DAY_FILL_PREVIEW_TITLE,
    ]
    if not slots:
        lines.append(SCHEDULE_DAY_FILL_PREVIEW_EMPTY)
        return "\n".join(lines)

    for slot in slots:
        subject = _escape(str(slot.get("subject") or ""))
        suffix = ""
        if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
            week_type = slot.get("week_type") or WEEK_TYPE_EVERY
            if week_type == WEEK_TYPE_EVEN:
                suffix = f" ({SCHEDULE_WEEK_EVEN_HEADER.lower()})"
            elif week_type == WEEK_TYPE_ODD:
                suffix = f" ({SCHEDULE_WEEK_ODD_HEADER.lower()})"
        lines.append(f"• {subject}{suffix}")
    return "\n".join(lines)



def _import_slot_line(slot: dict) -> str:
    """Строка слота в предпросмотре: номер пары и предмет (+ «✨» для нового)."""
    mark = SCHEDULE_IMPORT_NEW_SLOT_MARK if slot.get("is_new_subject") else ""
    return f"{_slot_label(slot)}{mark}"


def _render_import_days(slots: list[dict]) -> list[str]:
    """Слоты по дням: пустая строка, заголовок дня и его пары."""
    lines: list[str] = []
    for weekday, day_slots in _group_by_weekday(slots):
        lines.append("")
        lines.append(f"<b>{_weekday_name(weekday)}</b>")
        for slot in day_slots:
            lines.append(_import_slot_line(slot))
    return lines


def _has_parity_split(slots: list[dict]) -> bool:
    """Есть ли в черновике двухнедельные слоты (odd/even)."""
    return any(
        (slot.get("week_type") or WEEK_TYPE_EVERY)
        in (WEEK_TYPE_ODD, WEEK_TYPE_EVEN)
        for slot in slots
    )


def _render_import_text(
    header: str,
    slots: list[dict],
    shown: int,
    new_subjects: list[str],
    split_by_parity: bool,
) -> str:
    """Текст предпросмотра импорта для первых `shown` слотов.

    В двухнедельном формате (`odd`/`even` в черновике) предпросмотр делится
    на два блока: «Нечётная неделя» (`every` + `odd`) и «Чётная неделя»
    (`every` + `even`). Смешивать их в один список с метками (чёт)/(нечёт)
    значило бы показывать одну и ту же неделю дважды в одном списке.
    """
    lines: list[str] = [header]
    visible = slots[:shown]

    if split_by_parity:
        for parity, title in (
            (PARITY_ODD, SCHEDULE_IMPORT_ODD_HEADER),
            (PARITY_EVEN, SCHEDULE_IMPORT_EVEN_HEADER),
        ):
            block = [
                slot
                for slot in visible
                if (slot.get("week_type") or WEEK_TYPE_EVERY)
                in (WEEK_TYPE_EVERY, parity)
            ]
            if not block:
                continue
            lines.append("")
            lines.append(title)
            lines.extend(_render_import_days(block))
    else:
        lines.extend(_render_import_days(visible))

    if shown < len(slots):
        lines.append("")
        lines.append(
            SCHEDULE_IMPORT_TRUNCATED_TEMPLATE.format(
                shown=shown, total=len(slots)
            )
        )

    if new_subjects:
        lines.append("")
        lines.append(
            SCHEDULE_IMPORT_NEW_SUBJECTS_TEMPLATE.format(
                subjects=", ".join(_escape(str(name)) for name in new_subjects)
            )
        )

    return "\n".join(lines)


def format_schedule_draft(
    draft: dict,
    *,
    scope: str,
    has_existing: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    """Предпросмотр распознанного расписания перед записью.

    Слоты группируются по дням (0..6), показывается только номер пары и
    предмет — как в просмотре расписания. «✨» отмечает новые предметы.
    `has_existing` управляет набором кнопок: в непустой области предлагаем
    «Дополнить» или «Заменить целиком», в пустой — одну кнопку сохранения.
    Область импорта и число распознанных пар видны в самом предпросмотре.

    Если в черновике есть `odd`/`even`-слоты, предпросмотр делится на блоки
    «Нечётная неделя» и «Чётная неделя» (каждый — `every` + своя чётность),
    без меток (чёт)/(нечёт) у каждой пары.

    Слишком длинный список урезается по лимиту Telegram 4096: показываем
    первые N слотов и честный счётчик, а не падаем на отправке.
    """
    from bot.keyboards import schedule_import_confirm_keyboard

    slots = list(draft.get("slots") or [])
    new_subjects = list(draft.get("new_subjects") or [])
    scope_label = (
        SCHEDULE_SCOPE_PERSONAL_LABEL
        if scope == "personal"
        else SCHEDULE_SCOPE_GROUP_LABEL
    )
    header = "\n".join(
        (
            SCHEDULE_IMPORT_HEADER,
            SCHEDULE_IMPORT_SCOPE_LINE_TEMPLATE.format(scope=scope_label),
            SCHEDULE_IMPORT_COUNT_TEMPLATE.format(count=len(slots)),
        )
    )
    split_by_parity = _has_parity_split(slots)

    shown = len(slots)
    while True:
        text = _render_import_text(
            header, slots, shown, new_subjects, split_by_parity
        )
        if len(text) <= TEXT_LIMIT or shown <= 0:
            break
        shown -= 1

    return text, schedule_import_confirm_keyboard(has_existing=has_existing)


def _group_by_weekday_indexed(
    entries: list[dict],
) -> list[tuple[object, list[tuple[int, dict]]]]:
    """Сгруппировать слоты по дню недели, сохранив их индекс в списке.

    Индекс нужен недельному просмотру с заданиями: привязка задания считается
    по полному списку слотов (а не по урезанному), и по индексу её легко
    сопоставить с отрисованным слотом.
    """
    groups: dict[object, list[tuple[int, dict]]] = {}
    for index, entry in enumerate(entries):
        groups.setdefault(entry.get("weekday"), []).append((index, entry))

    return [
        (weekday, groups[weekday])
        for weekday in sorted(groups, key=_weekday_sort_key)
    ]


def _weekday_sort_key(weekday: object) -> tuple[int, str]:
    if isinstance(weekday, int) and 0 <= weekday <= 6:
        return (0, f"{weekday:02d}")
    return (1, str(weekday))


def _fill_empty_weekdays(
    groups: list[tuple[object, list[tuple[int, dict]]]],
) -> list[tuple[object, list[tuple[int, dict]]]]:
    """Дополнить неделю пустыми днями Пн–Вс.

    Дни без пар нужны, чтобы «Пар нет.» отличалось от «расписание не
    настроено». Нестандартные значения `weekday` остаются в конце, как их и
    сортировал `_group_by_weekday_indexed`.
    """
    known = {
        weekday: day_entries
        for weekday, day_entries in groups
        if isinstance(weekday, int) and 0 <= weekday <= 6
    }
    extra = [
        (weekday, day_entries)
        for weekday, day_entries in groups
        if not (isinstance(weekday, int) and 0 <= weekday <= 6)
    ]
    return [(weekday, known.get(weekday, [])) for weekday in range(7)] + extra


def _week_bounds(active: str, today: date) -> tuple[date, date]:
    """Реальные даты Пн–Вс для выбранной недельной вкладки."""
    monday_this = today - timedelta(days=today.weekday())
    if active == SCHEDULE_NAV_NEXT_WEEK:
        monday_this += timedelta(days=7)
    return monday_this, monday_this + timedelta(days=6)


def _filter_week_entries(
    entries: list[dict], week_parity: str | None, schedule_mode: str
) -> list[dict]:
    """Слоты, действующие на этой неделе.

    В режиме `biweekly` показываем только `every` и пары выбранной чётности:
    смешивать обе недели в одной вкладке нельзя — это два разных расписания.
    В режиме `weekly` действуют только `every` (как и в расчёте сроков).
    """
    filtered: list[dict] = []
    for entry in entries:
        week_type = entry.get("week_type") or WEEK_TYPE_EVERY
        if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
            if week_type == WEEK_TYPE_EVERY or week_type == week_parity:
                filtered.append(entry)
        elif week_type == WEEK_TYPE_EVERY:
            filtered.append(entry)
    return filtered


def week_entries_for_view(
    entries: list[dict],
    *,
    active: str,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
    today: date | None = None,
) -> tuple[date, date, str | None, list[dict]]:
    """Границы недели, её чётность и пары, действующие на этой неделе."""
    reference_today = today or date.today()
    active = normalize_schedule_view(active)
    week_start, week_end = _week_bounds(active, reference_today)
    week_parity = (
        _parity_for_date(week_start, reference_today, current_week_parity)
        if schedule_mode == SCHEDULE_MODE_BIWEEKLY
        else None
    )
    return (
        week_start,
        week_end,
        week_parity,
        _filter_week_entries(entries, week_parity, schedule_mode),
    )


def _attach_week_homework(
    entries: list[dict],
    homework_items: list[dict] | None,
    week_start: date,
    week_end: date,
) -> tuple[dict[int, list[dict]], list[dict]]:
    """Привязать задания недели к слотам без дублирования.

    Задание со сроком на этой неделе идёт под ПАРУ СВОЕГО ПРЕДМЕТА В ДЕНЬ
    СРОКА, и если таких пар несколько — под последнюю (первая — та же
    дисциплина, но другая пара). Задания, для которых пары в этот день нет
    (или нет предмета/срока), возвращаются отдельным списком — хендлер
    покажет их блоком «Вне пар».

    Возвращает `({индекс слота: [задания]}, [задания вне пар])`.
    """
    attached: dict[int, list[dict]] = {}
    outside: list[dict] = []
    if not homework_items:
        return attached, outside

    # Последняя пара каждого предмета в каждом дне недели.
    last_index: dict[tuple[object, str], int] = {}
    for index, entry in enumerate(entries):
        subject_key = _subject_key(entry.get("subject"))
        if subject_key:
            last_index[(entry.get("weekday"), subject_key)] = index

    for item in homework_items:
        deadline = _deadline_as_date(item.get("deadline"))
        if deadline is None or not (week_start <= deadline <= week_end):
            continue
        subject_key = _subject_key(item.get("subject"))
        index = (
            last_index.get((deadline.weekday(), subject_key))
            if subject_key
            else None
        )
        if index is None:
            outside.append(item)
        else:
            attached.setdefault(index, []).append(item)

    return attached, outside


def _week_header(active: str, week_start: date, week_end: date) -> str:
    """Заголовок недели: «📅 Эта неделя · 14.12 – 20.12».

    Период стоит ровно один раз — в заголовке; строка чётности ниже называет
    только слово, чтобы не дублировать те же даты.
    """
    label = SCHEDULE_WEEK_HEADERS.get(
        active, SCHEDULE_WEEK_HEADERS[SCHEDULE_NAV_THIS_WEEK]
    )
    return (
        f"📅 <b>{label} · {_short_date(week_start)} – "
        f"{_short_date(week_end)}</b>"
    )


def _render_schedule_text(
    entries: list[dict],
    shown: int,
    active: str,
    week_start: date,
    week_end: date,
    schedule_mode: str,
    week_parity: str | None,
    is_personal: bool,
    attached: dict[int, list[dict]],
    outside: list[dict],
    parity_hint: bool,
    telegram_user_id: int = 0,
    *,
    total_entries: int | None = None,
    page: int = 1,
    pages: int = 1,
    empty_text: str | None = None,
) -> str:
    """Текст недельного просмотра для первых `shown` слотов.

    Дни подписаны реальными датами (Пн–Вс выбранной недели), пары — только
    номером и предметом: время/аудитория/преподаватель живут в Mini App.
    Когда показаны все пары недели, перечислены все дни Пн–Вс: пустые
    подписаны «Пар нет.». Если расписание не настроено, `empty_text` заменяет
    весь список, чтобы не писать «Пар нет.» на каждый день.
    """
    lines: list[str] = [_week_header(active, week_start, week_end)]
    lines.append(_scope_line("personal" if is_personal else "group"))
    if (
        schedule_mode == SCHEDULE_MODE_BIWEEKLY
        and week_parity in SCHEDULE_PARITY_WEEK_LABELS
    ):
        lines.append(f"{SCHEDULE_PARITY_WEEK_LABELS[week_parity].capitalize()} неделя")

    total = total_entries if total_entries is not None else len(entries)
    if empty_text is not None:
        lines.append("")
        lines.append(empty_text)
    else:
        groups = _group_by_weekday_indexed(entries[:shown])
        # Все дни перечисляем, только когда показаны все пары недели: иначе
        # «Пар нет.» на невидимой странице соврёт про не показанные слоты.
        show_empty_days = shown >= total and pages == 1
        if show_empty_days:
            groups = _fill_empty_weekdays(groups)
        for weekday, day_entries in groups:
            title = f"<b>{_weekday_name(weekday)}</b>"
            if isinstance(weekday, int) and 0 <= weekday <= 6:
                title += f" · {_short_date(week_start + timedelta(days=weekday))}"
            lines.append("")
            if not day_entries and show_empty_days:
                lines.append(f"{title} — {SCHEDULE_NO_PARITY_LESSONS_TEXT}")
                continue
            lines.append(title)
            for index, entry in day_entries:
                # Предмет приходит из ответа бэкенда, но фактически его вводил
                # пользователь — экранируем (это делает `_slot_label`).
                lines.append(_slot_label(entry))
                for item in attached.get(index, []):
                    lines.append(
                        _homework_day_line(
                            item, telegram_user_id, "└ ", with_subject=False
                        )
                    )

        if pages > 1:
            lines.append("")
            lines.append(f"Страница {page} из {pages}")
        elif shown < total:
            lines.append("")
            lines.append(f"Показаны первые {shown} из {total}")

    if outside:
        lines.append("")
        lines.append(SCHEDULE_OUTSIDE_HEADER)
        for item in outside:
            lines.append(
                _homework_day_line(item, telegram_user_id, "• ", with_subject=True)
            )

    if parity_hint:
        lines.append("")
        lines.append(SCHEDULE_PARITY_UNUSED_HINT)

    return "\n".join(lines)


def format_schedule_week(
    entries: list[dict],
    *,
    is_personal: bool = False,
    limit: int = 30,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
    active: str = SCHEDULE_NAV_THIS_WEEK,
    homework_items: list[dict] | None = None,
    telegram_user_id: int = 0,
    today: date | None = None,
    page: int = 1,
    page_size: int | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Недельный просмотр: «Эта неделя» или «Следующая неделя».

    `active` выбирает неделю: текущую (Пн–Вс идущей недели) или следующую.
    В режиме `biweekly` показываются только пары чётности этой недели;
    чётность подписана словом и датами отдельной строкой, без меток у каждой
    пары. Задания берутся только с датами этой недели и крепятся под
    последней парой своего предмета в день срока; остальные — «Вне пар».

    Правка живёт в отдельном меню (`⚙️ Настроить`), поэтому здесь остаются
    только навигация по вкладкам и вход в настройку. Урезание по `limit` и
    лимиту Telegram (4096) учитывает и строки заданий: при переполнении
    показываем меньше слотов, а не теряем конец сообщения.
    """
    from bot.keyboards import schedule_nav_keyboard

    reference_today = today or date.today()
    active = normalize_schedule_view(active)
    if active not in SCHEDULE_WEEK_HEADERS:
        active = SCHEDULE_NAV_THIS_WEEK

    week_start, week_end = _week_bounds(active, reference_today)
    week_parity = (
        _parity_for_date(week_start, reference_today, current_week_parity)
        if schedule_mode == SCHEDULE_MODE_BIWEEKLY
        else None
    )
    week_entries = _filter_week_entries(entries, week_parity, schedule_mode)
    week_homework = [
        item
        for item in (homework_items or [])
        if (
            (deadline := _deadline_as_date(item.get("deadline"))) is not None
            and week_start <= deadline <= week_end
        )
    ]
    attached, outside = _attach_week_homework(
        week_entries, week_homework, week_start, week_end
    )
    parity_hint = (
        schedule_mode != SCHEDULE_MODE_BIWEEKLY
        and has_parity_entries(entries)
    )

    total = len(week_entries)
    if page_size:
        start, end, page, pages = _page_bounds(total, page, page_size)
        page_entries = week_entries[start:end]
        attached_page = {
            index - start: value
            for index, value in attached.items()
            if start <= index < end
        }
    else:
        start = 0
        page_entries = week_entries
        attached_page = attached
        pages = 1
    shown = max(0, min(len(page_entries), limit))
    # «Вне пар» показываем один раз — на последней странице.
    outside_page = outside if page == pages else []
    empty_text = (
        SCHEDULE_NOT_CONFIGURED_TEXT
        if not entries
        else SCHEDULE_WEEK_EMPTY_TEXT
        if not week_entries
        else None
    )

    while True:
        text = _render_schedule_text(
            page_entries,
            shown,
            active,
            week_start,
            week_end,
            schedule_mode,
            week_parity,
            is_personal,
            attached_page,
            outside_page,
            parity_hint,
            telegram_user_id=telegram_user_id,
            total_entries=total,
            page=page,
            pages=pages,
            empty_text=empty_text,
        )
        if len(text) <= TEXT_LIMIT or shown <= 0:
            break
        shown -= 1

    return text, schedule_nav_keyboard(active, "personal" if is_personal else "group")


def format_schedule(
    entries: list[dict],
    is_owner: bool = False,
    limit: int = 30,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
    *,
    is_personal: bool = False,
    active: str = SCHEDULE_NAV_THIS_WEEK,
    homework_items: list[dict] | None = None,
    telegram_user_id: int = 0,
    today: date | None = None,
    page: int = 1,
    page_size: int | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Совместимая обёртка над `format_schedule_week`.

    `is_owner` больше не влияет на клавиатуру: удаление слотов переехало в
    экран правки дня, а навигация нужна всем. Параметр оставлен, чтобы старые
    вызовы не падали. `homework_items`/`telegram_user_id` — задания рядом с
    парами (Шаг 19), `today` — точка отсчёта недель (для тестов).
    """
    return format_schedule_week(
        entries,
        is_personal=is_personal,
        limit=limit,
        schedule_mode=schedule_mode,
        current_week_parity=current_week_parity,
        active=active,
        homework_items=homework_items,
        telegram_user_id=telegram_user_id,
        today=today,
        page=page,
        page_size=page_size,
    )




# --- Уведомления о дедлайнах (Шаг 24.2a) ---

NOTIFICATION_DIGEST_HEADER = "🔔 <b>Напоминание о заданиях</b>"
NOTIFICATION_DIGEST_EMPTY_TEXT = "Актуальных заданий нет."
NOTIFICATION_OVERDUE_HEADER = "🔴 <b>Просрочено:</b>"
# Честная пометка, если сводка не влезла в лимит Telegram: лучше показать
# меньше заданий и сказать об этом, чем уронить отправку.
NOTIFICATION_DIGEST_TRUNCATED_TEXT = "… Остальные задания — в списке."

# Заголовки корзин «за N дней»: эмодзи и подпись, дата подставляется отдельно.
NOTIFICATION_BUCKET_LABELS: dict[int, tuple[str, str]] = {
    0: ("🔥", "На сегодня"),
    1: ("📅", "На завтра"),
    2: ("📆", "Через 2 дня"),
    3: ("📆", "Через 3 дня"),
    7: ("🗓", "Через неделю"),
}

# Горизонты напоминаний на русском (порядок — как у бэкенда).
NOTIFICATION_DAY_LABELS: dict[int, str] = {
    0: "В день сдачи",
    1: "За 1 день",
    2: "За 2 дня",
    3: "За 3 дня",
    7: "За неделю",
}
NOTIFICATION_DAYS_EMPTY = "Не выбраны"

NOTIFICATION_SETTINGS_HEADER = "🔔 <b>Настройки уведомлений</b>"
NOTIFICATION_ENABLED_ON = "✅ Включены"
NOTIFICATION_ENABLED_OFF = "🔕 Выключены"
NOTIFICATION_OVERDUE_ON = "✅ Включены"
NOTIFICATION_OVERDUE_OFF = "❌ Скрыты"
NOTIFICATION_TIMEZONE_AUTO = "авто"
NOTIFICATION_TIMEZONE_MANUAL = "вручную"

# Часовой пояс: смещение в минутах от UTC. +180 = UTC+3 (МСК).
TIMEZONE_MSK_OFFSET_MINUTES = 180
# Основные пояса для подменю выбора (каждый час от UTC+0 до UTC+12).
NOTIFICATION_TIMEZONE_OFFSETS = tuple(range(0, 13 * 60, 60))

# Пресеты времени отправки в подменю «⏰ Время».
NOTIFICATION_TIME_PRESETS = (
    "08:00",
    "09:00",
    "12:00",
    "18:00",
    "19:00",
    "20:00",
    "21:00",
    "22:00",
)


def format_timezone_label(offset_minutes: int) -> str:
    """Смещение от UTC в понятную человеку подпись: `UTC+3 (МСК)`, `UTC+5:30`.

    Дробные пояса (Индия, UTC+5:30) не теряют минуты. Нулевой пояс — `UTC+0`
    без пометки, чтобы не выдумывать название.
    """
    try:
        offset = int(offset_minutes)
    except (TypeError, ValueError):
        offset = 0
    sign = "+" if offset >= 0 else "-"
    hours, minutes = divmod(abs(offset), 60)
    label = f"UTC{sign}{hours}"
    if minutes:
        label += f":{minutes:02d}"
    if offset == TIMEZONE_MSK_OFFSET_MINUTES:
        label += " (МСК)"
    return label


def _notification_item_line(item: dict, *, with_deadline: bool = False) -> str:
    """Одна строка задания в сводке.

    Предмет жирным (если есть), описание экранируется и обрезается: текст
    пришёл от пользователя/LLM, HTML в нём сломал бы разметку Telegram.
    """
    subject = (item.get("subject") or "").strip()
    description = _escape(
        _truncate(item.get("description") or "", DESCRIPTION_TEXT_LIMIT)
    )
    if subject:
        line = f"• <b>{_escape(subject)}</b>"
        if description:
            line += f" — {description}"
    else:
        line = f"• {description or NO_SUBJECT_LABEL}"

    if item.get("is_personal"):
        line += f" {PERSONAL_MARK_COMPACT}"
    attachments_count = item.get("attachments_count") or 0
    if attachments_count:
        line += ATTACHMENT_MARK_TEMPLATE.format(count=attachments_count)
    if with_deadline:
        deadline = format_deadline(item.get("deadline"))
        if deadline:
            line += f" (срок {deadline})"
    return line


def _notification_bucket_header(bucket: dict) -> str:
    """Заголовок корзины: `🔥 <b>На сегодня (04.12):</b>`."""
    days_before = bucket.get("days_before")
    emoji, title = NOTIFICATION_BUCKET_LABELS.get(
        days_before, ("📆", f"Через {days_before} дн.")
    )
    date_text = format_deadline(bucket.get("target_date"))
    if date_text:
        return f"{emoji} <b>{title} ({date_text}):</b>"
    return f"{emoji} <b>{title}:</b>"


def format_notification_digest(due: dict) -> str:
    """Готовая сводка для одного получателя (`DueNotificationOut`).

    Просроченные идут первым блоком (они самые срочные), затем корзины «за N
    дней» в том порядке, в котором их отдал бэкенд. Если текст не влезает в
    лимит Telegram (4096), показываем меньше строк и честно подписываем это.
    """
    blocks: list[tuple[str, list[str]]] = []

    overdue = list(due.get("overdue") or [])
    if overdue:
        blocks.append(
            (
                NOTIFICATION_OVERDUE_HEADER,
                [
                    _notification_item_line(item, with_deadline=True)
                    for item in overdue
                ],
            )
        )

    for bucket in due.get("upcoming") or []:
        items = list(bucket.get("items") or [])
        if not items:
            continue
        blocks.append(
            (
                _notification_bucket_header(bucket),
                [_notification_item_line(item) for item in items],
            )
        )

    lines = [NOTIFICATION_DIGEST_HEADER]
    if not blocks:
        lines.append("")
        lines.append(NOTIFICATION_DIGEST_EMPTY_TEXT)
        return "\n".join(lines)

    truncated = False
    for header, item_lines in blocks:
        section = ["", header, *item_lines]
        if len("\n".join(lines + section)) <= TEXT_LIMIT:
            lines.extend(section)
            continue

        # Блок не влезает целиком — добавляем столько строк, сколько можно,
        # оставив место под пометку об урезании.
        for line in section:
            candidate = lines + [line, "", NOTIFICATION_DIGEST_TRUNCATED_TEXT]
            if len("\n".join(candidate)) > TEXT_LIMIT:
                break
            lines.append(line)
        truncated = True
        break

    if truncated:
        lines.append("")
        lines.append(NOTIFICATION_DIGEST_TRUNCATED_TEXT)

    text = "\n".join(lines)
    if len(text) > TEXT_LIMIT:  # pragma: no cover — страховка на границе
        text = text[: TEXT_LIMIT - len(ELLIPSIS)] + ELLIPSIS
    return text


def _notification_lead_days_text(days: int) -> str:
    """Окно ежедневных напоминаний: «в день сдачи», «за 7 дней»."""
    if days == 0:
        return "в день сдачи"
    if days % 10 == 1 and days % 100 != 11:
        word = "день"
    elif 2 <= days % 10 <= 4 and not 12 <= days % 100 <= 14:
        word = "дня"
    else:
        word = "дней"
    return f"за {days} {word} до сдачи"


def format_notification_settings(settings: dict) -> str:
    """Экран настроек уведомлений: статус, время, окно, пояс."""
    enabled = bool(settings.get("enabled"))
    overdue = bool(settings.get("include_overdue"))
    offset = settings.get("timezone_offset_minutes")
    if not isinstance(offset, int):
        offset = 0
    tz_mode = (
        NOTIFICATION_TIMEZONE_MANUAL
        if settings.get("timezone_is_manual")
        else NOTIFICATION_TIMEZONE_AUTO
    )
    notify_time = settings.get("notify_time") or "19:00"
    lead_days = settings.get("lead_days")
    if not isinstance(lead_days, int):
        lead_days = 1

    lines = [
        NOTIFICATION_SETTINGS_HEADER,
        f"Статус: {NOTIFICATION_ENABLED_ON if enabled else NOTIFICATION_ENABLED_OFF}",
        f"Время отправки: ⏰ {notify_time}",
        (
            "Напоминания: каждый день "
            f"{_notification_lead_days_text(lead_days)}"
        ),
        (
            "Просроченные: "
            f"{NOTIFICATION_OVERDUE_ON if overdue else NOTIFICATION_OVERDUE_OFF}"
        ),
        (
            f"Часовой пояс: {format_timezone_label(offset)} "
            f"({tz_mode})"
        ),
    ]
    return "\n".join(lines)
