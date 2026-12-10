"""Каталог экранов UX-контракта (`docs/BOT_UX.md`, раздел 3).

Здесь только метаданные: ничего не рисуется и не отправляется. `back` —
родительский Screen ID (кнопка «Назад» всегда несёт Action ID `nav.back`),
`cancel`, `primary`, `secondary` — Action ID каталога действий.

Типы экранов (раздел 2.1): root | sub | input | modal. Preview-экраны
описаны как `input`: это состояние ввода/подтверждения с возвратом к вводу.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from bot_shared.actions import ActionID
from bot_shared.texts import EMPTY_ACTUAL_LIST_TEXT, SERVICE_UNAVAILABLE_TEXT


class ScreenKind(StrEnum):
    """Тип экрана из раздела 2.1 UX-контракта."""

    ROOT = "root"
    SUB = "sub"
    INPUT = "input"
    MODAL = "modal"


@dataclass(frozen=True)
class ScreenSpec:
    """Метаданные одного логического экрана.

    `back` — Screen ID родителя (None у root и modal). Навигационное действие
    «Назад» всегда одно и то же (`nav.back`), поэтому отдельно не хранится.
    """

    id: str
    kind: ScreenKind
    title: str
    back: str | None = None
    cancel: str | None = None
    primary: tuple[str, ...] = field(default_factory=tuple)
    secondary: tuple[str, ...] = field(default_factory=tuple)
    empty: str | None = None
    error: str | None = None

    @property
    def back_action(self) -> str | None:
        """Action ID кнопки «Назад»: есть только там, где есть родитель."""
        return ActionID.NAV_BACK if self.back is not None else None


_NO_GROUP_EMPTY = "У вас ещё нет группы. Создайте свою или присоединитесь по коду."

#: Каталог всех Screen ID из раздела 3 UX-контракта.
SCREENS: dict[str, ScreenSpec] = {
    spec.id: spec
    for spec in (
        ScreenSpec(
            id="menu.main",
            kind=ScreenKind.ROOT,
            title="Главное меню",
            secondary=(
                ActionID.MENU_HOMEWORK,
                ActionID.MENU_SCHEDULE,
                ActionID.MENU_SEARCH,
                ActionID.MENU_GROUP,
            ),
            empty=_NO_GROUP_EMPTY,
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="group.card",
            kind=ScreenKind.ROOT,
            title="Карточка группы",
            primary=(ActionID.GROUP_MEMBERS_OPEN,),
            secondary=(
                ActionID.GROUP_QR,
                ActionID.GROUP_NOTIFICATIONS_OPEN,
                ActionID.GROUP_SETTINGS_OPEN,
                ActionID.GROUP_LEAVE_START,
            ),
            empty=_NO_GROUP_EMPTY,
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="group.members",
            kind=ScreenKind.SUB,
            title="Участники",
            back="group.card",
            empty="В группе пока только вы.",
            error="Не удалось загрузить состав, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="group.settings",
            kind=ScreenKind.SUB,
            title="Настройки группы",
            back="group.card",
            secondary=(ActionID.GROUP_LEAVE_START,),
            error="Не удалось сохранить настройку, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="group.leave",
            kind=ScreenKind.MODAL,
            title="Выход из группы",
            cancel=ActionID.GROUP_LEAVE_CANCEL,
            primary=(ActionID.GROUP_LEAVE_CONFIRM,),
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="schedule.view.today",
            kind=ScreenKind.ROOT,
            title="Расписание: сегодня",
            primary=(ActionID.SCHEDULE_MANAGE_OPEN,),
            secondary=(
                ActionID.SCHEDULE_SCOPE_GROUP,
                ActionID.SCHEDULE_SCOPE_PERSONAL,
                ActionID.SCHEDULE_VIEW_TAB,
            ),
            empty="Расписание не настроено.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="schedule.view.tomorrow",
            kind=ScreenKind.ROOT,
            title="Расписание: завтра",
            primary=(ActionID.SCHEDULE_MANAGE_OPEN,),
            secondary=(
                ActionID.SCHEDULE_SCOPE_GROUP,
                ActionID.SCHEDULE_SCOPE_PERSONAL,
                ActionID.SCHEDULE_VIEW_TAB,
            ),
            empty="Расписание не настроено.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="schedule.view.this_week",
            kind=ScreenKind.ROOT,
            title="Расписание: эта неделя",
            primary=(ActionID.SCHEDULE_MANAGE_OPEN,),
            secondary=(
                ActionID.SCHEDULE_SCOPE_GROUP,
                ActionID.SCHEDULE_SCOPE_PERSONAL,
                ActionID.SCHEDULE_VIEW_TAB,
            ),
            empty="Расписание не настроено.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="schedule.view.next_week",
            kind=ScreenKind.ROOT,
            title="Расписание: следующая неделя",
            primary=(ActionID.SCHEDULE_MANAGE_OPEN,),
            secondary=(
                ActionID.SCHEDULE_SCOPE_GROUP,
                ActionID.SCHEDULE_SCOPE_PERSONAL,
                ActionID.SCHEDULE_VIEW_TAB,
            ),
            empty="Расписание не настроено.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="schedule.manage",
            kind=ScreenKind.SUB,
            # «Назад» ведёт на вкладку, из которой открыли; по умолчанию «сегодня».
            title="Управление расписанием",
            back="schedule.view.today",
            primary=(ActionID.SCHEDULE_EDIT_DAY_OPEN,),
            secondary=(
                ActionID.SCHEDULE_SCOPE_GROUP,
                ActionID.SCHEDULE_SCOPE_PERSONAL,
                ActionID.SCHEDULE_IMPORT_START,
                ActionID.SCHEDULE_COPY,
                ActionID.SCHEDULE_CLEAR_START,
                ActionID.SCHEDULE_MODE_OPEN,
                ActionID.SCHEDULE_MODE_WEEKLY,
                ActionID.SCHEDULE_MODE_BIWEEKLY,
                ActionID.SCHEDULE_PARITY_SET,
            ),
            empty="Расписание не настроено.",
            error="Не удалось сохранить изменение, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="schedule.edit.day",
            kind=ScreenKind.SUB,
            title="Правка дня",
            back="schedule.manage",
            primary=(ActionID.SCHEDULE_ADD_START,),
            secondary=(
                ActionID.SCHEDULE_DAY_FILL,
                ActionID.SCHEDULE_DAY_FILL_CONFIRM,
                ActionID.SCHEDULE_DELETE_START,
                ActionID.SCHEDULE_DELETE_CANCEL,
            ),
            empty="Занятия не проводятся.",
            error="Не удалось сохранить изменение, день перечитан.",
        ),
        ScreenSpec(
            id="schedule.import",
            kind=ScreenKind.SUB,
            title="Импорт расписания",
            back="schedule.manage",
            primary=(ActionID.SCHEDULE_IMPORT_RECOGNIZE,),
            secondary=(
                ActionID.SCHEDULE_IMPORT_SCOPE,
                ActionID.SCHEDULE_IMPORT_APPEND,
                ActionID.SCHEDULE_IMPORT_REPLACE,
                ActionID.SCHEDULE_IMPORT_REPLACE_CONFIRM,
                ActionID.SCHEDULE_IMPORT_REPLACE_CANCEL,
                ActionID.SCHEDULE_IMPORT_DISCARD_CONFIRM,
                ActionID.SCHEDULE_IMPORT_DISCARD_CANCEL,
            ),
            empty="Отправьте текст, фото или файл.",
            error="Не удалось распознать расписание, повторите или введите вручную.",
        ),
        ScreenSpec(
            id="homework.list",
            kind=ScreenKind.ROOT,
            title="Список заданий",
            primary=(ActionID.HOMEWORK_ADD_START,),
            secondary=(ActionID.HOMEWORK_SORT_TOGGLE, ActionID.HOMEWORK_ARCHIVE_TOGGLE),
            empty=EMPTY_ACTUAL_LIST_TEXT,
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="homework.card",
            kind=ScreenKind.SUB,
            title="Карточка задания",
            back="homework.list",
            primary=(ActionID.HOMEWORK_TOGGLE,),
            secondary=(
                ActionID.HOMEWORK_FILES,
                ActionID.HOMEWORK_EDIT_START,
                ActionID.HOMEWORK_DELETE_START,
            ),
            error="Не удалось загрузить задание, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="homework.files",
            kind=ScreenKind.SUB,
            title="Вложения задания",
            back="homework.card",
            primary=(ActionID.HOMEWORK_FILES_ADD,),
            empty="Вложений нет.",
            error="Не удалось загрузить вложения, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="homework.add.preview",
            kind=ScreenKind.INPUT,
            title="Предпросмотр нового ДЗ",
            back="homework.list",
            cancel=ActionID.HOMEWORK_ADD_PREVIEW_CANCEL,
            primary=(ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM,),
            secondary=(
                ActionID.HOMEWORK_ADD_PREVIEW_CLARIFY,
                ActionID.HOMEWORK_ADD_PREVIEW_SCOPE,
            ),
            error="Не удалось разобрать текст. Попробуйте ещё раз или заполните вручную.",
        ),
        ScreenSpec(
            id="homework.edit.preview",
            kind=ScreenKind.INPUT,
            title="Предпросмотр правки ДЗ",
            back="homework.card",
            cancel=ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL,
            primary=(ActionID.HOMEWORK_EDIT_PREVIEW_APPLY,),
            secondary=(ActionID.HOMEWORK_EDIT_PREVIEW_CLARIFY,),
            empty="Изменений нет.",
            error="Не удалось разобрать правку. Попробуйте ещё раз или заполните вручную.",
        ),
        ScreenSpec(
            id="search.prompt",
            kind=ScreenKind.ROOT,
            title="Поиск: запрос",
            cancel=ActionID.SEARCH_CANCEL,
            primary=(ActionID.SEARCH_SUBMIT,),
            empty="Введите слово или фразу для поиска.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="search.results",
            kind=ScreenKind.SUB,
            title="Результаты поиска",
            back="search.prompt",
            primary=(ActionID.HOMEWORK_OPEN,),
            empty="Ничего не найдено. Попробуйте другие слова.",
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="notifications.settings",
            kind=ScreenKind.SUB,
            title="Настройки уведомлений",
            back="group.card",
            primary=(ActionID.NOTIFICATIONS_TOGGLE_ENABLED,),
            secondary=(
                ActionID.NOTIFICATIONS_TOGGLE_OVERDUE,
                ActionID.NOTIFICATIONS_DAYS_TOGGLE,
                ActionID.NOTIFICATIONS_TIME_OPEN,
                ActionID.NOTIFICATIONS_TIMEZONE_OPEN,
            ),
            error="Не удалось сохранить настройку, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="notifications.time",
            kind=ScreenKind.INPUT,
            title="Время сводки",
            back="notifications.settings",
            primary=(ActionID.NOTIFICATIONS_TIME_SET,),
            secondary=(ActionID.NOTIFICATIONS_TIME_CUSTOM,),
            error="Не понял время. Напишите в формате HH:MM, например 19:30.",
        ),
        ScreenSpec(
            id="notifications.timezone",
            kind=ScreenKind.SUB,
            title="Часовой пояс",
            back="notifications.settings",
            primary=(ActionID.NOTIFICATIONS_TIMEZONE_SET,),
            error="Не удалось сохранить пояс, попробуйте ещё раз.",
        ),
        ScreenSpec(
            id="onboarding.start",
            kind=ScreenKind.ROOT,
            title="Онбординг",
            primary=(ActionID.ONBOARDING_CREATE_START,),
            secondary=(ActionID.ONBOARDING_JOIN_START,),
            empty=_NO_GROUP_EMPTY,
            error=SERVICE_UNAVAILABLE_TEXT,
        ),
        ScreenSpec(
            id="onboarding.create",
            kind=ScreenKind.MODAL,
            title="Создание группы",
            cancel=ActionID.ONBOARDING_CREATE_CANCEL,
            primary=(ActionID.ONBOARDING_CREATE_CONFIRM,),
            error="Вы уже в группе — откройте карточку группы.",
        ),
        ScreenSpec(
            id="onboarding.join",
            kind=ScreenKind.INPUT,
            title="Вход по коду",
            back="onboarding.start",
            primary=(ActionID.ONBOARDING_JOIN_SUBMIT,),
            error="Код приглашения не найден — возможно, он устарел.",
        ),
    )
}
