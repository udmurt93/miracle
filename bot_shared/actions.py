"""Стабильные Action ID и совместимые алиасы старых логических ID.

Источник — `docs/BOT_UX.md`, раздел 14 (Action catalog). Action ID описывает
смысл действия и не зависит от транспорта: callback_data TG и payload VK
остаются прежними, переводить их на эти ID на шаге 29.2 не требуется.

`LEGACY_ALIASES` нужны стенду паритета (`tests/parity/`): он исторически
извлекает старые логические ID (`homework.draft.confirm`, `group.back`,
`notifications.open` и т.п.). `canonical_action()` переводит их в ID каталога,
поэтому сценарии и ожидаемые экраны менять не нужно.
"""

from __future__ import annotations

from enum import StrEnum


class ActionID(StrEnum):
    """Action ID из раздела 14 UX-контракта."""

    # Главное меню и общая навигация
    MENU_HOMEWORK = "menu.homework"
    MENU_SCHEDULE = "menu.schedule"
    MENU_SEARCH = "menu.search"
    MENU_GROUP = "menu.group"
    NAV_BACK = "nav.back"
    APP_OPEN = "app.open"

    # Онбординг
    ONBOARDING_START = "onboarding.start"
    ONBOARDING_CREATE = "onboarding.create"
    ONBOARDING_CREATE_START = "onboarding.create.start"
    ONBOARDING_CREATE_CONFIRM = "onboarding.create.confirm"
    ONBOARDING_CREATE_CANCEL = "onboarding.create.cancel"
    ONBOARDING_JOIN = "onboarding.join"
    ONBOARDING_JOIN_START = "onboarding.join.start"
    ONBOARDING_JOIN_SUBMIT = "onboarding.join.submit"
    ONBOARDING_JOIN_CANCEL = "onboarding.join.cancel"

    # Группа
    GROUP_MEMBERS_OPEN = "group.members.open"
    GROUP_QR = "group.qr"
    GROUP_NOTIFICATIONS_OPEN = "group.notifications.open"
    GROUP_SETTINGS_OPEN = "group.settings.open"
    GROUP_PERMISSION_TOGGLE = "group.permission.toggle"
    GROUP_POLICY_TOGGLE = "group.policy.toggle"
    GROUP_LEAVE_START = "group.leave.start"
    GROUP_LEAVE_CONFIRM = "group.leave.confirm"
    GROUP_LEAVE_CANCEL = "group.leave.cancel"

    # Расписание
    SCHEDULE_VIEW_TAB = "schedule.view.tab"
    SCHEDULE_SCOPE_GROUP = "schedule.scope.group"
    SCHEDULE_SCOPE_PERSONAL = "schedule.scope.personal"
    SCHEDULE_MANAGE_OPEN = "schedule.manage.open"
    SCHEDULE_MODE_OPEN = "schedule.mode.open"
    SCHEDULE_EDIT_DAY_OPEN = "schedule.edit.day.open"
    SCHEDULE_ADD_START = "schedule.add.start"
    SCHEDULE_DAY_FILL = "schedule.day.fill"
    SCHEDULE_DAY_FILL_CONFIRM = "schedule.day.fill.confirm"
    SCHEDULE_DAY_FILL_CANCEL = "schedule.day.fill.cancel"
    SCHEDULE_DELETE_START = "schedule.delete.start"
    SCHEDULE_DELETE_CONFIRM = "schedule.delete.confirm"
    SCHEDULE_DELETE_CANCEL = "schedule.delete.cancel"
    SCHEDULE_MODE_WEEKLY = "schedule.mode.weekly"
    SCHEDULE_MODE_BIWEEKLY = "schedule.mode.biweekly"
    SCHEDULE_PARITY_SET = "schedule.parity.set"
    SCHEDULE_COPY = "schedule.copy"
    SCHEDULE_CLEAR_START = "schedule.clear.start"
    SCHEDULE_CLEAR_CONFIRM = "schedule.clear.confirm"
    SCHEDULE_CLEAR_CANCEL = "schedule.clear.cancel"
    SCHEDULE_IMPORT_START = "schedule.import.start"
    SCHEDULE_IMPORT_SCOPE = "schedule.import.scope"
    SCHEDULE_IMPORT_RECOGNIZE = "schedule.import.recognize"
    SCHEDULE_IMPORT_APPEND = "schedule.import.append"
    SCHEDULE_IMPORT_REPLACE = "schedule.import.replace"
    SCHEDULE_IMPORT_REPLACE_CONFIRM = "schedule.import.replace.confirm"
    SCHEDULE_IMPORT_REPLACE_CANCEL = "schedule.import.replace.cancel"
    SCHEDULE_IMPORT_DISCARD_CONFIRM = "schedule.import.discard.confirm"
    SCHEDULE_IMPORT_DISCARD_CANCEL = "schedule.import.discard.cancel"

    # Домашние задания
    HOMEWORK_OPEN = "homework.open"
    HOMEWORK_CARD_BACK = "homework.card.back"
    HOMEWORK_TOGGLE = "homework.toggle"
    HOMEWORK_FILES = "homework.files"
    HOMEWORK_FILES_ADD = "homework.files.add"
    HOMEWORK_EDIT_START = "homework.edit.start"
    HOMEWORK_EDIT_PREVIEW_APPLY = "homework.edit.preview.apply"
    HOMEWORK_EDIT_PREVIEW_CLARIFY = "homework.edit.preview.clarify"
    HOMEWORK_EDIT_PREVIEW_BACK = "homework.edit.preview.back"
    HOMEWORK_EDIT_PREVIEW_CANCEL = "homework.edit.preview.cancel"
    HOMEWORK_EDIT_MANUAL = "homework.edit.manual"
    HOMEWORK_EDIT_MANUAL_SUBJECT = "homework.edit.manual.subject"
    HOMEWORK_EDIT_MANUAL_DESCRIPTION = "homework.edit.manual.description"
    HOMEWORK_EDIT_MANUAL_DEADLINE = "homework.edit.manual.deadline"
    HOMEWORK_EDIT_MANUAL_DEADLINE_NONE = "homework.edit.manual.deadline.none"
    HOMEWORK_DELETE_START = "homework.delete.start"
    HOMEWORK_DELETE_CONFIRM = "homework.delete.confirm"
    HOMEWORK_DELETE_CANCEL = "homework.delete.cancel"
    HOMEWORK_SORT_TOGGLE = "homework.sort.toggle"
    HOMEWORK_ARCHIVE_TOGGLE = "homework.archive.toggle"
    HOMEWORK_ADD_START = "homework.add.start"
    HOMEWORK_ADD_PREVIEW_CONFIRM = "homework.add.preview.confirm"
    HOMEWORK_ADD_PREVIEW_CLARIFY = "homework.add.preview.clarify"
    HOMEWORK_ADD_PREVIEW_SCOPE = "homework.add.preview.scope"
    HOMEWORK_ADD_PREVIEW_CANCEL = "homework.add.preview.cancel"
    HOMEWORK_ADD_PREVIEW_DUPLICATE_SKIP = "homework.add.preview.duplicate.skip"
    HOMEWORK_ADD_PREVIEW_DUPLICATE_FORCE = "homework.add.preview.duplicate.force"
    HOMEWORK_ADD_MANUAL_SUBJECT = "homework.add.manual.subject"
    HOMEWORK_ADD_MANUAL_DESCRIPTION = "homework.add.manual.description"
    HOMEWORK_ADD_MANUAL_DEADLINE = "homework.add.manual.deadline"
    HOMEWORK_ADD_MANUAL_DEADLINE_NONE = "homework.add.manual.deadline.none"

    # Постраничные списки и поиск
    LIST_PREV_PAGE = "list.prev_page"
    LIST_NEXT_PAGE = "list.next_page"
    SEARCH_SUBMIT = "search.submit"
    SEARCH_CANCEL = "search.cancel"
    SEARCH_NEW = "search.new"

    # Уведомления
    NOTIFICATIONS_TOGGLE_ENABLED = "notifications.toggle.enabled"
    NOTIFICATIONS_TOGGLE_OVERDUE = "notifications.toggle.overdue"
    NOTIFICATIONS_DAYS_TOGGLE = "notifications.days.toggle"
    NOTIFICATIONS_TIME_OPEN = "notifications.time.open"
    NOTIFICATIONS_TIME_SET = "notifications.time.set"
    NOTIFICATIONS_TIME_CUSTOM = "notifications.time.custom"
    NOTIFICATIONS_TIMEZONE_OPEN = "notifications.timezone.open"
    NOTIFICATIONS_TIMEZONE_SET = "notifications.timezone.set"


#: Все допустимые Action ID в виде строк — удобно для проверок инвариантов.
ACTION_IDS: frozenset[str] = frozenset(action.value for action in ActionID)

#: Подписи разделов главного меню из `bot_shared.labels`, нормализованные
#: стендом (`menu:<подпись>`) — в Action ID.
_MENU_LABEL_ACTIONS: dict[str, ActionID] = {
    "📋 задания": ActionID.MENU_HOMEWORK,
    "📅 расписание": ActionID.MENU_SCHEDULE,
    "🔍 поиск": ActionID.MENU_SEARCH,
    "👥 группа": ActionID.MENU_GROUP,
}

#: Старые логические ID стенда паритета → Action ID каталога.
#: Ничего не переименовываем в ботах: это только нормализация для тестов.
LEGACY_ALIASES: dict[str, ActionID] = {
    # Главное меню и Mini App
    "app:open": ActionID.APP_OPEN,
    # Онбординг
    "onboarding:start": ActionID.ONBOARDING_START,
    "onboarding:create": ActionID.ONBOARDING_CREATE,
    "onboarding:create:confirm": ActionID.ONBOARDING_CREATE_CONFIRM,
    "onboarding:create:cancel": ActionID.ONBOARDING_CREATE_CANCEL,
    "onboarding:join": ActionID.ONBOARDING_JOIN,
    "onboarding:join:cancel": ActionID.ONBOARDING_JOIN_CANCEL,
    "cancel": ActionID.ONBOARDING_JOIN_CANCEL,
    # Домашние задания
    "homework.list": ActionID.MENU_HOMEWORK,
    "homework.open": ActionID.HOMEWORK_OPEN,
    "homework.toggle": ActionID.HOMEWORK_TOGGLE,
    "homework.files": ActionID.HOMEWORK_FILES,
    "homework.sort": ActionID.HOMEWORK_SORT_TOGGLE,
    "homework.archive": ActionID.HOMEWORK_ARCHIVE_TOGGLE,
    "homework.back": ActionID.NAV_BACK,
    "homework.page": ActionID.LIST_NEXT_PAGE,
    "homework.add": ActionID.HOMEWORK_ADD_START,
    "homework.edit": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.subject": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.description": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.deadline": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.cancel": ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL,
    # Старые callback'и ручной правки остаются алиасами нового LLM-flow.
    "hw_edit": ActionID.HOMEWORK_EDIT_START,
    "hw_edit_back": ActionID.HOMEWORK_EDIT_PREVIEW_BACK,
    "hw_edit_cancel": ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL,
    "hw_ed_subj": ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT,
    "hw_ed_desc": ActionID.HOMEWORK_EDIT_MANUAL_DESCRIPTION,
    "hw_ed_date": ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE,
    "homework.delete": ActionID.HOMEWORK_DELETE_START,
    "homework.draft": ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM,
    "homework.draft.confirm": ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM,
    "homework.draft.clarify": ActionID.HOMEWORK_ADD_PREVIEW_CLARIFY,
    "homework.draft.cancel": ActionID.HOMEWORK_ADD_PREVIEW_CANCEL,
    "homework.draft.duplicate_skip": ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_SKIP,
    "homework.draft.duplicate_force": ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_FORCE,
    "homework.draft.scope": ActionID.HOMEWORK_ADD_PREVIEW_SCOPE,
    "homework.scope": ActionID.HOMEWORK_ADD_PREVIEW_SCOPE,
    # Ручное заполнение нового ДЗ: старые callback'и остаются алиасами.
    "homework.manual.subject": ActionID.HOMEWORK_ADD_MANUAL_SUBJECT,
    "homework.manual.description": ActionID.HOMEWORK_ADD_MANUAL_DESCRIPTION,
    "homework.manual.deadline": ActionID.HOMEWORK_ADD_MANUAL_DEADLINE,
    "homework.manual.deadline.none": ActionID.HOMEWORK_ADD_MANUAL_DEADLINE_NONE,
    # Группа
    "group.qr": ActionID.GROUP_QR,
    "group.settings": ActionID.GROUP_SETTINGS_OPEN,
    "group.leave": ActionID.GROUP_LEAVE_START,
    "group.back": ActionID.NAV_BACK,
    "members.permission": ActionID.GROUP_PERMISSION_TOGGLE,
    "members.policy": ActionID.GROUP_POLICY_TOGGLE,
    # Расписание
    "schedule.view": ActionID.SCHEDULE_VIEW_TAB,
    "schedule.scope": ActionID.SCHEDULE_SCOPE_GROUP,
    "schedule.settings": ActionID.SCHEDULE_MANAGE_OPEN,
    "schedule.settings.scope": ActionID.SCHEDULE_SCOPE_GROUP,
    "schedule.page": ActionID.LIST_NEXT_PAGE,
    "schedule.edit": ActionID.SCHEDULE_EDIT_DAY_OPEN,
    "schedule.edit.day": ActionID.SCHEDULE_EDIT_DAY_OPEN,
    "schedule.add": ActionID.SCHEDULE_ADD_START,
    "schedule.add.cancel": ActionID.NAV_BACK,
    "schedule.add.week_type": ActionID.SCHEDULE_PARITY_SET,
    "schedule.fill": ActionID.SCHEDULE_DAY_FILL,
    "schedule.day.fill": ActionID.SCHEDULE_DAY_FILL,
    "schedule.fill.confirm": ActionID.SCHEDULE_DAY_FILL_CONFIRM,
    "schedule.day.fill.confirm": ActionID.SCHEDULE_DAY_FILL_CONFIRM,
    "schedule.fill.cancel": ActionID.SCHEDULE_DAY_FILL_CANCEL,
    "schedule.day.fill.cancel": ActionID.SCHEDULE_DAY_FILL_CANCEL,
    "schedule.delete": ActionID.SCHEDULE_DELETE_START,
    "schedule.delete.confirm": ActionID.SCHEDULE_DELETE_CONFIRM,
    "schedule.delete.cancel": ActionID.SCHEDULE_DELETE_CANCEL,
    "schedule.mode": ActionID.SCHEDULE_MODE_BIWEEKLY,
    "schedule.parity": ActionID.SCHEDULE_PARITY_SET,
    "schedule.copy": ActionID.SCHEDULE_COPY,
    "schedule.clear": ActionID.SCHEDULE_CLEAR_START,
    "schedule.import": ActionID.SCHEDULE_IMPORT_START,
    "schedule.import.scope": ActionID.SCHEDULE_IMPORT_SCOPE,
    "schedule.import.recognize": ActionID.SCHEDULE_IMPORT_RECOGNIZE,
    "schedule.import.save": ActionID.SCHEDULE_IMPORT_APPEND,
    "schedule.import.append": ActionID.SCHEDULE_IMPORT_APPEND,
    "schedule.import.replace": ActionID.SCHEDULE_IMPORT_REPLACE,
    "schedule.import.replace.confirm": ActionID.SCHEDULE_IMPORT_REPLACE_CONFIRM,
    "schedule.import.replace.cancel": ActionID.SCHEDULE_IMPORT_REPLACE_CANCEL,
    "schedule.import.discard": ActionID.NAV_BACK,
    "schedule.import.discard.confirm": ActionID.SCHEDULE_IMPORT_DISCARD_CONFIRM,
    "schedule.import.discard.cancel": ActionID.SCHEDULE_IMPORT_DISCARD_CANCEL,
    "schedule.import.cancel": ActionID.NAV_BACK,
    # Поиск
    "search.cancel": ActionID.SEARCH_CANCEL,
    # Уведомления
    "notifications.open": ActionID.GROUP_NOTIFICATIONS_OPEN,
    "notifications.open_list": ActionID.MENU_HOMEWORK,
    "notifications.toggle": ActionID.NOTIFICATIONS_TOGGLE_ENABLED,
    "notifications.overdue": ActionID.NOTIFICATIONS_TOGGLE_OVERDUE,
    "notifications.days": ActionID.NOTIFICATIONS_DAYS_TOGGLE,
    "notifications.time": ActionID.NOTIFICATIONS_TIME_OPEN,
    "notifications.time.set": ActionID.NOTIFICATIONS_TIME_SET,
    "notifications.time.custom": ActionID.NOTIFICATIONS_TIME_CUSTOM,
    "notifications.timezone": ActionID.NOTIFICATIONS_TIMEZONE_OPEN,
    "notifications.timezone.set": ActionID.NOTIFICATIONS_TIMEZONE_SET,
}

#: Префикс старых menu-действий стенда: `menu:<подпись раздела>`.
_MENU_PREFIX = "menu:"


def _normalize_label(value: str) -> str:
    return " ".join(value.split()).casefold().replace("ё", "е")


def canonical_action(raw: str) -> str:
    """Вернуть Action ID каталога для старого логического ID.

    - `menu:<подпись>` переводится в `menu.homework` и т.п.;
    - известный старый ID берётся из `LEGACY_ALIASES`;
    - уже канонический Action ID и всё незнакомое возвращаются как есть,
      чтобы расхождение было видно в тестах, а не молча терялось.
    """
    value = (raw or "").strip()
    if value.startswith(_MENU_PREFIX):
        label = _normalize_label(value[len(_MENU_PREFIX) :])
        mapped = _MENU_LABEL_ACTIONS.get(label)
        return str(mapped) if mapped is not None else value
    mapped = LEGACY_ALIASES.get(value)
    return str(mapped) if mapped is not None else value


def is_known_action(raw: str) -> bool:
    """True, если после нормализации это Action ID из каталога."""
    return canonical_action(raw) in ACTION_IDS
