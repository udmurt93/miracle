"""Общие тексты, которые уже совпадают в Telegram- и VK-боте.

Здесь только то, что действительно дублируется в обоих ботах и не меняет
поведение при переносе. Экраны, форматтеры и пользовательские тексты сюда
пока не переезжают: это делают шаги 29.3–29.9.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable

# Только известные теги Telegram: произвольное `<...>` может быть математикой
# или текстом пользователя, его трогать нельзя.
_TELEGRAM_HTML_TAG_RE = re.compile(
    r"</?(?:b|strong|i|em|u|ins|s|strike|del|a|code|pre|blockquote|span|tg-spoiler)"
    r"(?:\s[^>]*)?\s*/?>",
    re.IGNORECASE,
)


def to_plain_text(text: str) -> str:
    """Telegram HTML → plain text: раскрыть сущности и снять разметку.

    Нужен VK-боту (он не умеет HTML) и TG-форматтерам: данные от
    пользователя/LLM иногда приходят с `<b>` как символами. Снимаем только
    известные теги, чтобы не испортить текст вида `5 < 6 > 3`.
    """
    value = html.unescape(str(text or ""))
    return _TELEGRAM_HTML_TAG_RE.sub("", value)

# Типизированные ошибки API (одинаковые в bot/ и vk_bot/).
SERVICE_UNAVAILABLE_TEXT = "Сервис временно недоступен, попробуйте через минуту."
GENERIC_ERROR_TEXT = "Что-то пошло не так. Попробуйте позже."
NOT_IN_GROUP_TEXT = "Вы не в группе. Создайте её или присоединитесь по коду."
OWNER_ONLY_TEXT = "Доступно только владельцу группы."
INVALID_INVITE_CODE_TEXT = "Код приглашения не найден — возможно, он устарел."
STALE_PREVIEW_TEXT = "Предпросмотр устарел. Откройте карточку заново."
QR_ERROR_TEXT = "Не удалось отправить QR-код, попробуйте позже."


def api_error_text(status_code: int | None) -> str:
    """Текст ошибки API: None — сеть, 5xx — сервис, остальное — общая ошибка."""
    if status_code is None or status_code >= 500:
        return SERVICE_UNAVAILABLE_TEXT
    return GENERIC_ERROR_TEXT


# --- Онбординг (`docs/BOT_UX.md`, разделы 10 и 13.3) ---
ONBOARDING_START_TEXT = (
    "У вас ещё нет группы. Создайте свою или присоединитесь по коду."
)
ONBOARDING_CREATE_CONFIRM_TEXT = "Создать группу? Вы станете её владельцем."
ONBOARDING_JOIN_PROMPT_TEXT = "Пришлите код приглашения текстом."
ONBOARDING_ALREADY_IN_GROUP_CREATE_TEXT = (
    "Вы уже состоите в группе — создать новую нельзя."
)
ONBOARDING_ALREADY_IN_GROUP_JOIN_TEXT = (
    "Вы уже состоите в группе — чтобы перейти в другую, сначала выйдите из текущей."
)
MENU_HINT_TEXT = "Меню с разделами — всегда внизу 👇"
MENU_HIDDEN_AFTER_LEAVE_TEXT = (
    "Вы вышли из группы. Кнопки меню скрыты — /start начнёт заново."
)
LEAVE_OWNER_WARNING_TEXT = (
    "Вы владелец. После выхода владение перейдёт случайному участнику; "
    "если вы последний — группа удалится вместе с заданиями и расписанием."
)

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

# --- LLM-правка существующего ДЗ (раздел 7.4) ---
HOMEWORK_EDIT_PROMPT_TEXT = (
    "Напишите, что изменить. Например: «перенеси срок на пятницу»."
)
HOMEWORK_EDIT_CLARIFICATION_PROMPT_TEXT = "Напишите уточнение одним сообщением."
HOMEWORK_EDIT_PREVIEW_HEADER = "✏️ Предпросмотр изменений"
HOMEWORK_EDIT_NO_CHANGES_TEXT = "Изменений нет."
HOMEWORK_EDIT_STALE_PREVIEW_TEXT = STALE_PREVIEW_TEXT
HOMEWORK_EDIT_MANUAL_FALLBACK_TEXT = (
    "Не удалось распознать правку. Измените поля вручную."
)
HOMEWORK_EDIT_APPLIED_TEXT = "✅ Задание обновлено"
HOMEWORK_EDIT_EMPTY_SUBJECT_TEXT = "без предмета"
HOMEWORK_EDIT_EMPTY_DESCRIPTION_TEXT = "пусто"
HOMEWORK_EDIT_EMPTY_DEADLINE_TEXT = "без срока"
HOMEWORK_EDIT_FROM_SCHEDULE_TEXT = "по расписанию"
HOMEWORK_EDIT_FROM_DATE_TEXT = "по дате"

# Сколько раундов уточнения допускаем на одну LLM-правку.
MAX_EDIT_CLARIFICATION_ROUNDS = 5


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


def homework_edit_value_lines(
    fields: list[dict], *, format_deadline: Callable[[object], str | None]
) -> list[str]:
    """Строки preview «было → станет» для изменённых полей (общие для ботов).

    `format_deadline` — функция форматирования даты конкретного бота: TG
    экранирует HTML, VK рисует обычный текст, но сами значения и порядок
    строк обязаны совпадать.
    """
    formatter = format_deadline

    def _subject(value: object) -> str:
        return str(value) if value else HOMEWORK_EDIT_EMPTY_SUBJECT_TEXT

    def _description(value: object) -> str:
        return str(value) if value else HOMEWORK_EDIT_EMPTY_DESCRIPTION_TEXT

    def _deadline(value: object) -> str:
        formatted = formatter(value)
        return formatted if formatted is not None else HOMEWORK_EDIT_EMPTY_DEADLINE_TEXT

    lines: list[str] = []
    for field in fields:
        name = field.get("field")
        before = field.get("before")
        after = field.get("after")
        if name == "subject":
            lines.append(f"📚 Предмет: {_subject(before)} → {_subject(after)}")
        elif name == "description":
            lines.append(
                f"📝 Описание: {_description(before)} → {_description(after)}"
            )
        elif name == "deadline":
            lines.append(f"📅 Срок: {_deadline(before)} → {_deadline(after)}")
        elif name == "deadline_from_schedule":
            if after:
                lines.append(f"📅 Срок: {HOMEWORK_EDIT_FROM_SCHEDULE_TEXT}")
            else:
                lines.append(f"📅 Срок: {HOMEWORK_EDIT_FROM_DATE_TEXT}")
    return lines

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
# VK-файлы собираются автоматически: отдельного счётчика и кнопки нет.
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
SCHEDULE_IMPORT_FILES_LIMIT_TEXT = (
    "К импорту можно приложить не больше {limit} файлов."
)
