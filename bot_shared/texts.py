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
SCHEDULE_MODE_WEEKLY_LINE = "Режим: 1 неделя"
SCHEDULE_MODE_BIWEEKLY_LINE_TEMPLATE = "Режим: 2 недели, текущая неделя: {parity}"
SCHEDULE_PARITY_EVEN_TEXT = "чётная"
SCHEDULE_PARITY_ODD_TEXT = "нечётная"

# Заголовки групп пар в режиме двух недель.
SCHEDULE_WEEK_EVERY_HEADER = "Каждую неделю"
SCHEDULE_WEEK_EVEN_HEADER = "Чётная неделя"
SCHEDULE_WEEK_ODD_HEADER = "Нечётная неделя"

# Подтверждение удаления пары — в том же экране, без нового Screen ID.
SCHEDULE_DELETE_PAIR_CONFIRM_TEMPLATE = "Удалить пару «{subject}»?"

# Предпросмотр заполнения дня текстом.
SCHEDULE_DAY_FILL_PREVIEW_TITLE = "Будут добавлены пары:"
SCHEDULE_DAY_FILL_PREVIEW_EMPTY = "Ничего не распознано."
