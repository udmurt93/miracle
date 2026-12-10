"""Общие тексты, которые уже совпадают в Telegram- и VK-боте.

Здесь только то, что действительно дублируется в обоих ботах и не меняет
поведение при переносе. Экраны, форматтеры и пользовательские тексты сюда
пока не переезжают: это делают шаги 29.3–29.9.
"""

# Типизированные ошибки API (одинаковые в bot/ и vk_bot/).
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."

# Пустой список актуальных заданий (`docs/BOT_UX.md`, раздел 13.3).
EMPTY_ACTUAL_LIST_TEXT = "Актуальных заданий нет. Добавьте первое."
# Пустой архив — отдельное состояние, это не ошибка (раздел 13.3).
EMPTY_ARCHIVE_LIST_TEXT = "В архиве пусто."

# --- Экраны заданий: карточка, файлы, поиск (разделы 7.1–7.4, 8.3) ---
HOMEWORK_NO_SUBJECT_TEXT = "Без предмета"
HOMEWORK_CARD_HEADER = "📋 Задание"
HOMEWORK_STATUS_DONE_TEXT = "✅ выполнено"
HOMEWORK_STATUS_PENDING_TEXT = "⏳ не выполнено"
HOMEWORK_SCOPE_GROUP_TEXT = "👥 групповое"
HOMEWORK_SCOPE_PERSONAL_TEXT = "👤 личное"
HOMEWORK_NO_DEADLINE_TEXT = "не указан"
HOMEWORK_OVERDUE_TEXT = " ⏰ просрочено"
HOMEWORK_FILES_HEADER = "📎 Вложения задания"
EMPTY_FILES_TEXT = "Вложений нет."
HOMEWORK_FILES_DELETE_HINT = "Нажмите «❌», чтобы удалить файл."
# Подсказка к primary «➕ Добавить»: свободный текст — тот же draft-flow.
HOMEWORK_ADD_PROMPT_TEXT = (
    "Отправьте задание свободным текстом — я разберу его сам."
)

HOMEWORK_DELETE_CONFIRM_TEXT = "Удалить задание? Это действие нельзя отменить."

# --- Ручное заполнение нового ДЗ (раздел 7.3, fallback без LLM) ---
HOMEWORK_MANUAL_PREVIEW_TITLE = (
    "Не удалось распознать задание. Заполните поля вручную."
)
HOMEWORK_MANUAL_NO_SUBJECT_TEXT = "не указан"
HOMEWORK_MANUAL_NO_DESCRIPTION_TEXT = "не заполнено"
HOMEWORK_MANUAL_DESCRIPTION_REQUIRED_TEXT = (
    "Добавьте описание задания — без него сохранить нельзя."
)
HOMEWORK_MANUAL_SUBJECT_PROMPT = (
    "📚 Напишите предмет одним сообщением. "
    "Чтобы убрать предмет, отправьте «-»."
)
HOMEWORK_MANUAL_DESCRIPTION_PROMPT = "📝 Напишите описание задания:"
HOMEWORK_MANUAL_DEADLINE_PROMPT = (
    "📅 Введите срок: ДД.ММ.ГГГГ, ДД.ММ или ГГГГ-ММ-ДД."
)
HOMEWORK_MANUAL_DEADLINE_INVALID_TEXT = (
    "Не понял дату. Введите её как ДД.ММ.ГГГГ, ДД.ММ или ГГГГ-ММ-ДД."
)

SEARCH_PROMPT_TEXT = "🔍 Введите слово или фразу для поиска:"
SEARCH_EMPTY_QUERY_TEXT = "Введите слово или фразу для поиска."
SEARCH_EMPTY_RESULTS_TEXT = "Ничего не найдено. Попробуйте другие слова."


def format_file_size(size: object) -> str | None:
    """Размер вложения по-человечески; None — размера нет."""
    if not isinstance(size, int) or size <= 0:
        return None
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} МБ"
    if size >= 1024:
        return f"{size / 1024:.0f} КБ"
    return f"{size} Б"


def format_attachment_line(number: int, attachment: dict) -> str:
    """Строка вложения, одинаковая в TG и VK: «1. файл (mime, 2.0 КБ)»."""
    kind = "фото" if attachment.get("file_type") == "photo" else "файл"
    mime = attachment.get("mime_type")
    size = attachment.get("file_size")
    details = [part for part in (mime, format_file_size(size)) if part]
    suffix = f" ({', '.join(details)})" if details else ""
    return f"{number}. {kind}{suffix}"

# Пустые состояния расписания (`docs/BOT_UX.md`, раздел 6.4):
# область без пар и день без пар при настроенном расписании.
SCHEDULE_NOT_CONFIGURED_TEXT = "Расписание не настроено."
SCHEDULE_NO_LESSONS_TEXT = "Занятия не проводятся."
# Пустая группа чётности внутри дня, где пары вообще есть.
SCHEDULE_NO_PARITY_LESSONS_TEXT = "Пар нет."

# Область и режим расписания: одна строка, без отдельного экрана.
SCHEDULE_SCOPE_GROUP_LABEL = "👥 Общее"
SCHEDULE_SCOPE_PERSONAL_LABEL = "👤 Личное"
SCHEDULE_SCOPE_LINE_TEMPLATE = "Показываю: {scope}"
SCHEDULE_MODE_WEEKLY_LINE = "Режим: одна неделя"
SCHEDULE_MODE_BIWEEKLY_LINE_TEMPLATE = (
    "Режим: две недели\nТекущая неделя: {parity} ({start}–{end})"
)
SCHEDULE_PARITY_EVEN_TEXT = "чётная"
SCHEDULE_PARITY_ODD_TEXT = "нечётная"

# Выбор режима недели — промежуточный шаг внутри `schedule.manage`,
# отдельного Screen ID нет.
SCHEDULE_MODE_MENU_TEMPLATE = "Режим недели\n\n{current}\n\nВыберите режим:"
SCHEDULE_PARITY_PROMPT_TEXT = "Какая неделя идёт сейчас?"
SCHEDULE_PARITY_CURRENT_TEMPLATE = "Сейчас: {parity}."
# Честно объясняем судьбу слотов чёт/нечет при переходе на одну неделю.
SCHEDULE_WEEKLY_KEEPS_PARITY_HINT = (
    "Пары с пометкой (чёт)/(нечёт) останутся и снова станут видны "
    "при возврате в режим двух недель."
)

# Подтверждение сброса личного расписания (раздел 13.2).
SCHEDULE_CLEAR_CONFIRM_TEXT = (
    "Сбросить личное расписание? Снова будет действовать общее."
)

# Заголовки групп пар в режиме двух недель.
SCHEDULE_WEEK_EVERY_HEADER = "Каждую неделю"
SCHEDULE_WEEK_EVEN_HEADER = "Чётная неделя"
SCHEDULE_WEEK_ODD_HEADER = "Нечётная неделя"

# Подтверждение удаления пары — в том же экране, без нового Screen ID.
SCHEDULE_DELETE_PAIR_CONFIRM_TEMPLATE = "Удалить пару «{subject}»?"

# Предпросмотр заполнения дня текстом.
SCHEDULE_DAY_FILL_PREVIEW_TITLE = "Будут добавлены пары:"
SCHEDULE_DAY_FILL_PREVIEW_EMPTY = "Ничего не распознано."

# --- Импорт расписания (`schedule.import`, разделы 6.5 и 13.4) ---
SCHEDULE_IMPORT_PROMPT_TEMPLATE = (
    "🤖 Импорт расписания\n\n"
    "Область импорта: {scope}\n\n"
    "Отправьте расписание одним сообщением:\n"
    "• фото или скриншот (JPG/PNG)\n"
    "• таблицу (CSV или XLSX, до 10 МБ)\n"
    "• или список текстом (например: «Пн: математика, физика»)"
)
# VK-файлы собираются в одном сообщении: показываем прогресс сбора.
SCHEDULE_IMPORT_FILES_PROMPT_TEMPLATE = (
    "{prompt}\n\nПриложено файлов: {count} из {limit}."
)
SCHEDULE_IMPORT_PARSE_ERROR_TEXT = (
    "Не удалось разобрать файл или текст. Проверьте формат и попробуйте ещё раз."
)
SCHEDULE_IMPORT_EMPTY_TEXT = (
    "Не удалось найти пары. Попробуйте отправить другое фото/файл "
    "или написать текстом."
)
SCHEDULE_IMPORT_OTHER_MEDIA_TEXT = (
    "Отправьте фото, таблицу (CSV/XLSX) или текст расписания."
)
SCHEDULE_IMPORT_STALE_TEXT = "Этот предпросмотр устарел. Загрузите заново."
SCHEDULE_IMPORT_REPLACE_CONFIRM_TEXT = (
    "Заменить расписание целиком? Текущие пары будут удалены."
)
SCHEDULE_IMPORT_DISCARD_CONFIRM_TEXT = "Отбросить распознанное расписание?"
SCHEDULE_IMPORT_SCOPE_LOCKED_TEXT = (
    "Область импорта уже выбрана. Завершите импорт или отмените его."
)
SCHEDULE_IMPORT_CANCELLED_TEXT = "Импорт отменён."
SCHEDULE_IMPORT_SAVED_TOAST = "Сохранено"
SCHEDULE_IMPORT_FILES_ADDED_TEXT = "✅ Файл добавлен."
SCHEDULE_IMPORT_FILES_ADDED_MANY_TEXT = "✅ Файлы добавлены."
SCHEDULE_IMPORT_FILES_LIMIT_TEXT = (
    "К импорту можно приложить не больше {limit} файлов."
)
