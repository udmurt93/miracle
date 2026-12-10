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
