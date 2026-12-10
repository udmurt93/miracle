"""Общие тексты, которые уже совпадают в Telegram- и VK-боте.

Здесь только то, что действительно дублируется в обоих ботах и не меняет
поведение при переносе. Экраны, форматтеры и пользовательские тексты сюда
пока не переезжают: это делают шаги 29.3–29.9.
"""

# Типизированные ошибки API (одинаковые в bot/ и vk_bot/).
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."

# Пустой список актуальных заданий (`docs/BOT_UX.md`, раздел 13.3).
EMPTY_ACTUAL_LIST_TEXT = "Актуальных заданий нет."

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
