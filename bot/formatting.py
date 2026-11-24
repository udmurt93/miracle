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
from datetime import date, datetime

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# Подпись для заданий без определённого предмета (LLM не смогла его найти).
NO_SUBJECT_LABEL = "Без предмета"
EMPTY_LIST_TEXT = "Заданий пока нет."
# Вариант текста, когда актуальных заданий нет, но архив доступен по кнопке:
# иначе пользователь прочитал бы «заданий нет», хотя они есть в архиве.
EMPTY_ACTUAL_LIST_TEXT = "Актуальных заданий нет."

# Пометка просроченного задания: срок уже прошёл, а пользователь его не сдал.
OVERDUE_MARK = " ⚠️ (просрочено)"

# Переключатель архива внизу списка (Шаг 11.2).
ARCHIVE_SHOW_BUTTON_TEXT = "📦 Показать архив"
ARCHIVE_HIDE_BUTTON_TEXT = "📋 Только актуальные"
ARCHIVE_SHOW_CALLBACK = "list:archive:1"
ARCHIVE_HIDE_CALLBACK = "list:archive:0"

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
MEMBER_NAME_BUTTON_LIMIT = 30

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
SCHEDULE_SUBJECT_BUTTON_LIMIT = 25
SCHEDULE_ADD_BUTTON_TEXT = "➕ Добавить предмет"
SCHEDULE_ADD_CALLBACK = "sched_add:start"

# Режимы расписания и типы недели слота (Шаг 13.3). Значения совпадают с
# бэкендом (crud.SCHEDULE_MODE_*, crud.WEEK_TYPE_*).
SCHEDULE_MODE_WEEKLY = "weekly"
SCHEDULE_MODE_BIWEEKLY = "biweekly"
WEEK_TYPE_EVERY = "every"
WEEK_TYPE_ODD = "odd"
WEEK_TYPE_EVEN = "even"
PARITY_ODD = "odd"
PARITY_EVEN = "even"

# Шапка режима «две недели» и подпись текущей недели в ней.
SCHEDULE_BIWEEKLY_HEADER = "📅 Режим: 2 недели"
SCHEDULE_PARITY_SUFFIXES = {
    PARITY_ODD: " (сейчас нечётная)",
    PARITY_EVEN: " (сейчас чётная)",
}
# Пометки мигающих слотов — и в тексте, и в подписи кнопки удаления.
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


def _truncate(text: str, limit: int) -> str:
    """Обрезать строку до `limit` символов, добавив многоточие."""
    if len(text) <= limit:
        return text
    return text[:limit] + ELLIPSIS


def _escape(text: str) -> str:
    """Экранировать HTML во всём, что пришло от LLM или пользователя."""
    return html.escape(text, quote=False)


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


def _render(
    items: list[dict],
    telegram_user_id: int,
    shown: int,
    total: int,
    reference_date: date,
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
            lines.append(line)

            marker = "↩️" if completed else "✅"
            # В подписи кнопки HTML не экранируем: Telegram не разбирает
            # разметку в тексте инлайн-кнопок, поэтому «&amp;» показался бы
            # пользователю буквально.
            button_label = _truncate(raw_description, DESCRIPTION_BUTTON_LIMIT)
            row = [
                InlineKeyboardButton(
                    text=f"{marker} {number}. {button_label}",
                    callback_data=f"toggle:{item['id']}",
                )
            ]
            if attachments_count:
                # Вторая кнопка в ТОМ ЖЕ ряду: иначе список с вложениями
                # растягивается вдвое по высоте и кнопки-переключатели
                # соседних заданий разъезжаются.
                row.append(
                    InlineKeyboardButton(
                        text=ATTACHMENT_BUTTON_TEMPLATE.format(
                            count=attachments_count
                        ),
                        callback_data=f"{ATTACHMENT_FILES_CALLBACK_PREFIX}{item['id']}",
                    )
                )
            rows.append(row)

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    keyboard = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    return "\n".join(lines), keyboard


def _archive_toggle_row(include_archived: bool) -> list[InlineKeyboardButton]:
    """Одна кнопка-переключатель архива (всегда нижней строкой списка)."""
    if include_archived:
        return [
            InlineKeyboardButton(
                text=ARCHIVE_HIDE_BUTTON_TEXT,
                callback_data=ARCHIVE_HIDE_CALLBACK,
            )
        ]
    return [
        InlineKeyboardButton(
            text=ARCHIVE_SHOW_BUTTON_TEXT,
            callback_data=ARCHIVE_SHOW_CALLBACK,
        )
    ]


def format_homework_list(
    items: list[dict],
    telegram_user_id: int,
    limit: int = 30,
    today: date | None = None,
    include_archived: bool = False,
    show_archive_toggle: bool = False,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Отформатировать список ДЗ: текст (HTML) и клавиатуру отметок.

    Возвращает `(text, keyboard)`. Для пустого списка — сообщение об
    отсутствии заданий и `None` вместо клавиатуры. Если заданий больше
    `limit`, показываем первые `limit` и подписываем, сколько всего. Если
    даже урезанный текст не влезает в лимит Telegram (4096), показываем
    меньше заданий и обновляем подпись «Показаны первые N из M».

    `today` — «сегодня» для пометки просрочки: инъектируется, чтобы тест на
    границу не зависел от календаря (как `today` в `crud.list_homework`).
    `include_archived`/`show_archive_toggle` описывают активный фильтр списка:
    при `show_archive_toggle=True` внизу клавиатуры появляется кнопка
    переключения архива, и она остаётся даже на пустом списке — иначе из
    группы, где все задания старше 7 дней, архив было бы не открыть.
    """
    reference_date = today or date.today()

    if not items:
        if not show_archive_toggle:
            return EMPTY_LIST_TEXT, None
        # Архив показан, но и он пуст — «Заданий пока нет» честнее.
        text = EMPTY_LIST_TEXT if include_archived else EMPTY_ACTUAL_LIST_TEXT
        return text, InlineKeyboardMarkup(
            inline_keyboard=[_archive_toggle_row(include_archived)]
        )

    total = len(items)
    shown = max(1, min(total, limit))
    while True:
        text, keyboard = _render(
            items, telegram_user_id, shown, total, reference_date
        )
        if len(text) <= TEXT_LIMIT or shown <= 1:
            break
        shown -= 1

    if show_archive_toggle:
        rows = list(keyboard.inline_keyboard) if keyboard is not None else []
        rows.append(_archive_toggle_row(include_archived))
        keyboard = InlineKeyboardMarkup(inline_keyboard=rows)

    return text, keyboard


def format_search_results(
    items: list[dict],
    telegram_user_id: int,
    query: str,
    limit: int = 20,
    today: date | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Собрать результаты поиска по заданиям: заголовок с запросом + список.

    Тело списка рисует `format_homework_list`, чтобы кнопки отметки выполнения
    и нумерация были ровно такими же, как в `/list`. Переключателя архива здесь
    нет: поиск и так смотрит все задания группы, включая архивные.
    """
    if not items:
        return SEARCH_EMPTY_TEMPLATE.format(query=_escape(query)), None

    list_text, keyboard = format_homework_list(
        items,
        telegram_user_id,
        limit=limit,
        today=today,
        show_archive_toggle=False,
    )
    header = f"🔍 <b>Найдено по запросу «{_escape(query)}»:</b>\n\n"
    return header + list_text, keyboard


def format_homework_draft(draft: dict, attachments_count: int = 0) -> str:
    """Собрать предпросмотр черновика ДЗ (HTML) для подтверждения.

    `draft` — ответ бэкенда (`HomeworkDraftOut`): subject, description, deadline,
    needs_clarification, clarification_question, is_duplicate,
    duplicate_description. Всё, что пришло от LLM, экранируется: сообщение
    уходит с `parse_mode=HTML`.

    `attachments_count` — сколько файлов пользователь уже приложил к черновику
    (оно живёт в FSM, а не в ответе бэкенда: подтверждение файлы только
    принимает). Ноль — строки о вложениях нет, чтобы предпросмотр текстового
    задания выглядел как раньше.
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
    lines = [
        f"<b>{DRAFT_HEADER}</b>",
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


def format_members(
    members: list[dict],
    posting_policy: str,
    limit: int = 30,
) -> tuple[str, InlineKeyboardMarkup]:
    """Собрать список участников группы и клавиатуру управления правами.

    `members` — ответ бэкенда (`MemberOut`): telegram_user_id, full_name,
    is_owner, can_post. Клавиатура непустая всегда: внизу кнопка смены
    политики для новых участников. У владельца кнопки нет — его собственное
    право публикации снять нельзя. Если участников больше `limit`, показываем
    первых `limit` и подписываем, сколько всего.
    """
    total = len(members)
    shown = max(0, min(total, limit))

    lines: list[str] = [f"<b>{MEMBER_LIST_HEADER}</b>"]
    rows: list[list[InlineKeyboardButton]] = []

    for number, member in enumerate(members[:shown], start=1):
        telegram_user_id = member["telegram_user_id"]
        # Имя приходит из Telegram, поэтому экранируем его для HTML.
        raw_name = member.get("full_name") or f"Участник {telegram_user_id}"
        is_owner = bool(member.get("is_owner"))

        line = f"{number}. {_escape(raw_name)}"
        if is_owner:
            lines.append(f"{line} (владелец)")
            continue
        lines.append(line)

        can_post = bool(member.get("can_post"))
        marker = "✅" if can_post else "🚫"
        # В подписи кнопки имя не экранируем: Telegram не разбирает HTML в
        # тексте инлайн-кнопок, и «&amp;» показался бы пользователю буквально.
        button_name = _truncate(raw_name, MEMBER_NAME_BUTTON_LIMIT)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{marker} {button_name}",
                    # callback_data несёт НОВОЕ значение права, а не текущее.
                    callback_data=f"perm:{telegram_user_id}:{0 if can_post else 1}",
                )
            ]
        )

    if shown < total:
        lines.append("")
        lines.append(f"Показаны первые {shown} из {total}")

    if posting_policy == POSTING_POLICY_EVERYONE:
        policy_text = "Новым участникам: запретить"
        policy_value = POSTING_POLICY_OWNER_ONLY
    else:
        policy_text = "Новым участникам: разрешить добавлять"
        policy_value = POSTING_POLICY_EVERYONE

    can_add = "да" if posting_policy == POSTING_POLICY_EVERYONE else "нет"
    lines.append("")
    lines.append(f"Новые участники сразу могут добавлять задания: {can_add}")
    rows.append(
        [
            InlineKeyboardButton(
                text=policy_text,
                callback_data=f"policy:{policy_value}",
            )
        ]
    )

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _weekday_name(weekday: object) -> str:
    """Полное название дня недели; неожиданное значение — как есть."""
    if isinstance(weekday, int) and 0 <= weekday < len(WEEKDAY_NAMES):
        return WEEKDAY_NAMES[weekday]
    return str(weekday)


def _weekday_short(weekday: object) -> str:
    """Короткое название дня недели (Пн..Вс) для подписи кнопки."""
    if isinstance(weekday, int) and 0 <= weekday < len(WEEKDAY_SHORT_NAMES):
        return WEEKDAY_SHORT_NAMES[weekday]
    return str(weekday)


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


def _render_schedule_text(
    entries: list[dict],
    shown: int,
    schedule_mode: str,
    current_week_parity: str | None,
) -> str:
    """Текст расписания для первых `shown` слотов (без клавиатуры)."""
    lines: list[str] = []
    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        # В weekly шапки нет: режим по умолчанию не заслуживает строки.
        lines.append(
            SCHEDULE_BIWEEKLY_HEADER
            + SCHEDULE_PARITY_SUFFIXES.get(current_week_parity or "", "")
        )

    if not entries:
        lines.append(SCHEDULE_EMPTY_TEXT)
    else:
        for weekday, day_entries in _group_by_weekday(entries[:shown]):
            lines.append(f"<b>{_weekday_name(weekday)}</b>")
            for entry in day_entries:
                # Предмет приходит из ответа бэкенда, но фактически его вводил
                # пользователь — экранируем.
                lines.append(
                    f"• {_escape(entry.get('subject') or '')}"
                    f"{_week_type_suffix(entry)}"
                )

        if shown < len(entries):
            lines.append("")
            lines.append(f"Показаны первые {shown} из {len(entries)}")

    if schedule_mode != SCHEDULE_MODE_BIWEEKLY and has_parity_entries(entries):
        lines.append("")
        lines.append(SCHEDULE_PARITY_UNUSED_HINT)

    return "\n".join(lines)


def format_schedule(
    entries: list[dict],
    is_owner: bool,
    limit: int = 30,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    current_week_parity: str | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Собрать расписание группы: текст (HTML) и клавиатуру управления.

    `entries` — ответ бэкенда (`ScheduleEntryOut`): id, weekday, subject,
    week_type. Слоты группируются по дню недели, предметы экранируются:
    сообщение уходит с `parse_mode=HTML`. Участник только смотрит
    (`keyboard is None`), владелец получает кнопку удаления на каждый
    показанный слот, кнопку добавления и управление режимом расписания.

    `schedule_mode`/`current_week_parity` — режим группы и чётность идущей
    недели (оба поля приходят из `GET /groups/me`). В режиме `biweekly` в шапку
    выводится режим и текущая неделя, а мигающие слоты помечаются « (нечёт)» /
    « (чёт)»; в режиме `weekly` такие пометки не влияют на сроки, поэтому внизу
    появляется пояснение — иначе пользователь не поймёт, почему у предмета
    пропал дедлайн после переключения режима.

    Если слотов больше `limit`, показываем первые `limit` и подписываем,
    сколько всего. Если даже урезанный текст не влезает в лимит Telegram
    (4096), показываем меньше слотов и обновляем подпись «Показаны первые N».
    """
    total = len(entries)
    shown = max(0, min(total, limit))

    # Урезаем по количеству символов, а не только по числу слотов: длинные
    # названия предметов в сумме дают «Message is too long» на 4096 символах.
    while True:
        text = _render_schedule_text(
            entries, shown, schedule_mode, current_week_parity
        )
        if len(text) <= TEXT_LIMIT or shown <= 0:
            break
        shown -= 1

    shown_entries = entries[:shown]

    if not is_owner:
        # Обычный участник расписание только читает.
        return text, None

    rows: list[list[InlineKeyboardButton]] = []
    for entry in shown_entries:
        raw_subject = entry.get("subject") or ""
        # В подписи кнопки HTML не экранируем: Telegram не разбирает разметку в
        # тексте инлайн-кнопок, и «&amp;» показался бы пользователю буквально.
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"🗑 {_weekday_short(entry.get('weekday'))}: "
                        f"{_truncate(raw_subject, SCHEDULE_SUBJECT_BUTTON_LIMIT)}"
                        f"{_week_type_suffix(entry)}"
                    ),
                    callback_data=f"sched_del:{entry['id']}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=SCHEDULE_ADD_BUTTON_TEXT,
                callback_data=SCHEDULE_ADD_CALLBACK,
            )
        ]
    )
    rows.extend(_schedule_mode_rows(schedule_mode))

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _schedule_mode_rows(schedule_mode: str) -> list[list[InlineKeyboardButton]]:
    """Кнопки управления режимом расписания (только для владельца).

    В обоих режимах включение `biweekly` открывает выбор чётности, поэтому
    callback у «включить» и «сменить чётность» один и тот же.
    """
    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        return [
            [
                InlineKeyboardButton(
                    text=SCHEDULE_CHANGE_PARITY_BUTTON_TEXT,
                    callback_data=SCHEDULE_ENABLE_BIWEEKLY_CALLBACK,
                )
            ],
            [
                InlineKeyboardButton(
                    text=SCHEDULE_ENABLE_WEEKLY_BUTTON_TEXT,
                    callback_data=SCHEDULE_ENABLE_WEEKLY_CALLBACK,
                )
            ],
        ]
    return [
        [
            InlineKeyboardButton(
                text=SCHEDULE_ENABLE_BIWEEKLY_BUTTON_TEXT,
                callback_data=SCHEDULE_ENABLE_BIWEEKLY_CALLBACK,
            )
        ]
    ]


