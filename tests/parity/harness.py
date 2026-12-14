"""Стенд паритета: один сценарий — два бота — один логический экран.

Здесь нет ни сети, ни БД, ни LLM: бэкенд подменён `FakeBackend`, Telegram —
`FakeSession` из `tests/unit/conftest.py`, VK — `FakeVkBot`. Хендлеры при этом
настоящие, поэтому расхождение в тексте/кнопках видно как расхождение ботов,
а не форматтеров.

См. `docs/BOT_PARITY.md` — канонические сценарии и разрешённые различия.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, timedelta

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

from bot import api_client
from bot.api_client import ApiError
from bot_shared.actions import ActionID, canonical_action
from tests.unit.conftest import FakeSession, feed_callback, feed_message
from vk_bot.fsm import Fsm
from vk_bot.handlers import dispatch_callback, dispatch_message
from vk_bot.keyboards import main_keyboard
from vk_bot.longpoll import VkCallback, VkMessage

USER_ID = 100
USER_NAME = "Иван Петров"
BOT_USERNAME = "miracle_bot"
TODAY = date.today()
DEADLINE = TODAY + timedelta(days=2)

GROUP = {
    "id": 1,
    "name": "11А",
    "invite_code": "ABC123",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC123",
    "is_owner": True,
    "can_post": True,
    "posting_policy": "everyone",
    "schedule_mode": "weekly",
    "current_week_parity": None,
    "has_group_schedule": True,
    "has_personal_schedule": False,
}

MEMBERS = [
    {
        "telegram_user_id": 100,
        "vk_user_id": 100,
        "first_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 101,
        "vk_user_id": 101,
        "first_name": "Мария",
        "is_owner": False,
        "can_post": True,
    },
]

HOMEWORK_ITEMS = [
    {
        "id": 5,
        "subject": "Математика",
        "description": "Параграф 12, задачи 3-5",
        "deadline": DEADLINE.isoformat(),
        "is_personal": False,
        "can_edit": True,
        "completed_by": [],
        "attachments": [
            {
                "id": 11,
                "file_type": "file",
                "mime_type": "application/pdf",
                "file_size": 2048,
            }
        ],
    },
    {
        "id": 6,
        "subject": "Физика",
        "description": "Лабораторная работа",
        "deadline": None,
        "is_personal": True,
        "can_edit": True,
        "completed_by": [USER_ID],
        "attachments": [],
    },
]

SCHEDULE_ENTRIES = [
    {
        "id": 1,
        "weekday": TODAY.weekday(),
        "subject": "Математика",
        "lesson_number": 2,
        "lesson_time": "10:00",
        "room": "204",
        "teacher": "Иванов",
        "week_type": "every",
    }
]

NOTIFICATION_SETTINGS = {
    "enabled": True,
    "notify_time": "19:00",
    "lead_days": 1,
    "include_overdue": True,
    "timezone_offset_minutes": 180,
    "timezone_is_manual": False,
}


# ---------------------------------------------------------------------------
# Логический экран
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Screen:
    """Одно исходящее сообщение бота в сравнимой форме."""

    text: str
    buttons: tuple[str, ...] = ()
    actions: frozenset[str] = frozenset()
    kind: str = "message"

    @property
    def plain(self) -> str:
        return html.unescape(re.sub(r"<[^>]+>", "", self.text or ""))

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(
            value
            for value in (_normalize(line) for line in self.plain.splitlines())
            if value
        )


def _normalize(value: str | None) -> str:
    return " ".join((value or "").split()).casefold().replace("ё", "е")


def _action_from_label(label: str) -> str | None:
    """Логический смысл кнопки по её подписи (одна для TG и VK)."""
    value = label.strip()
    low = _normalize(value)
    if value.startswith(("✅", "↩")):
        return "homework.toggle"
    if value.startswith("📎"):
        return "homework.files"
    if value.startswith("✏"):
        return "homework.edit"
    if value.startswith("🗑"):
        return "homework.delete"
    if value.startswith("🗄") or low.startswith("📋 актуальные"):
        return "homework.archive"
    if low.startswith("◀") and ("списк" in low or "назад" in low):
        return "homework.back"
    if value.startswith("📚"):
        return "homework.edit.subject"
    if value.startswith("📝"):
        return "homework.edit.description"
    if value.startswith("📅"):
        return "homework.edit.deadline"
    return None


_TG_CALLBACK_ACTIONS = (
    ("onboarding:create:confirm", ActionID.ONBOARDING_CREATE_CONFIRM),
    ("onboarding:create:cancel", ActionID.ONBOARDING_CREATE_CANCEL),
    ("onboarding:create", ActionID.ONBOARDING_CREATE),
    ("onboarding:join:cancel", ActionID.ONBOARDING_JOIN_CANCEL),
    ("onboarding:join", ActionID.ONBOARDING_JOIN),
    ("hw_del_ok:", "homework.delete.confirm"),
    ("hw_del_cancel:", "homework.delete.cancel"),
    ("hw_del:", "homework.delete"),
    ("hw_ed_subj", "homework.edit.subject"),
    ("hw_ed_desc", "homework.edit.description"),
    ("hw_ed_date", "homework.edit.deadline"),
    ("hw_ed_att_add", "homework.files.add"),
    ("hw_ed_att_del", "homework.files"),
    ("hw_ed_att", "homework.files"),
    ("hw_ed_cancel", "homework.edit.cancel"),
    ("hw_edit_back", ActionID.HOMEWORK_EDIT_PREVIEW_BACK),
    ("hw_edit_cancel", ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL),
    ("homework.edit.start:", ActionID.HOMEWORK_EDIT_START),
    ("homework.edit.preview.apply:", ActionID.HOMEWORK_EDIT_PREVIEW_APPLY),
    ("homework.edit.preview.clarify:", ActionID.HOMEWORK_EDIT_PREVIEW_CLARIFY),
    ("homework.edit.preview.back:", ActionID.HOMEWORK_EDIT_PREVIEW_BACK),
    ("homework.edit.preview.cancel:", ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL),
    ("homework.edit.manual.subject:", ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT),
    ("homework.edit.manual.description:", ActionID.HOMEWORK_EDIT_MANUAL_DESCRIPTION),
    ("homework.edit.manual.deadline.none:", ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE_NONE),
    ("homework.edit.manual.deadline:", ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE),
    ("homework.edit.manual:", ActionID.HOMEWORK_EDIT_MANUAL),
    ("hw_edit:", "homework.edit"),
    ("hw_card:", "homework.open"),
    ("hw_back:", "homework.card.back"),
    ("hw_toggle:", "homework.toggle"),
    ("hw_add", "homework.add"),
    ("homework.add.start", ActionID.HOMEWORK_ADD_START),
    ("homework.add.preview.confirm", ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM),
    ("homework.add.preview.duplicate.force", ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_FORCE),
    ("homework.add.preview.duplicate.skip", ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_SKIP),
    ("homework.add.preview.clarify", ActionID.HOMEWORK_ADD_PREVIEW_CLARIFY),
    ("homework.add.preview.cancel", ActionID.HOMEWORK_ADD_PREVIEW_CANCEL),
    ("homework.add.preview.scope", ActionID.HOMEWORK_ADD_PREVIEW_SCOPE),
    ("homework.add.manual.subject", ActionID.HOMEWORK_ADD_MANUAL_SUBJECT),
    ("homework.add.manual.description", ActionID.HOMEWORK_ADD_MANUAL_DESCRIPTION),
    ("homework.add.manual.deadline.none", ActionID.HOMEWORK_ADD_MANUAL_DEADLINE_NONE),
    ("homework.add.manual.deadline", ActionID.HOMEWORK_ADD_MANUAL_DEADLINE),
    ("hw_files_back:", "nav.back"),
    ("hw_files_del:", "homework.files"),
    ("hw_scope:toggle", "homework.draft.scope"),
    ("hw:dup_skip", "homework.draft.duplicate_skip"),
    ("hw:confirm", "homework.draft.confirm"),
    ("hw:clarify", "homework.draft.clarify"),
    ("hw:cancel", "homework.draft.cancel"),
    ("hw_scope:", "homework.scope"),
    ("hw:", "homework.draft"),
    ("toggle:", "homework.toggle"),
    ("files:", "homework.files"),
    ("list:archive:", "homework.archive"),
    ("list:sort:", "homework.sort"),
    ("sched_view:", "schedule.view"),
    ("sched_scope:group", ActionID.SCHEDULE_SCOPE_GROUP),
    ("sched_scope:personal", ActionID.SCHEDULE_SCOPE_PERSONAL),
    ("sched_back", "nav.back"),
    ("sched_cfg:group", ActionID.SCHEDULE_SCOPE_GROUP),
    ("sched_cfg:personal", ActionID.SCHEDULE_SCOPE_PERSONAL),
    ("sched_cfg:", "schedule.settings.scope"),
    ("sched_cfg", "schedule.settings"),
    ("sched_copy", "schedule.copy"),
    ("sched_clear_ok", ActionID.SCHEDULE_CLEAR_CONFIRM),
    ("sched_clear_cancel", ActionID.SCHEDULE_CLEAR_CANCEL),
    ("sched_clear", "schedule.clear"),
    ("sched_edit:", "schedule.edit"),
    ("sched_eday:", "schedule.edit.day"),
    ("sched_del_ok:", ActionID.SCHEDULE_DELETE_CONFIRM),
    ("sched_del_cancel:", ActionID.SCHEDULE_DELETE_CANCEL),
    ("sched_del:", "schedule.delete"),
    ("sched_add:cancel", "schedule.add.cancel"),
    ("sched_add:", "schedule.add"),
    ("sched_wtype:", ActionID.SCHEDULE_PARITY_SET),
    ("sched_fill_ok:", ActionID.SCHEDULE_DAY_FILL_CONFIRM),
    ("sched_fill_cancel:", ActionID.SCHEDULE_DAY_FILL_CANCEL),
    ("sched_fill:", ActionID.SCHEDULE_DAY_FILL),
    ("sched_mode:biweekly", ActionID.SCHEDULE_MODE_BIWEEKLY),
    ("sched_mode:weekly", ActionID.SCHEDULE_MODE_WEEKLY),
    ("sched_mode_cancel", ActionID.NAV_BACK),
    ("sched_mode", ActionID.SCHEDULE_MODE_OPEN),
    ("sched_parity_cancel", ActionID.NAV_BACK),
    ("sched_mode:", "schedule.mode"),
    ("sched_parity:", "schedule.parity"),
    ("sched_imp:start:", "schedule.import"),
    ("sched_imp:scope:", "schedule.import.scope"),
    ("sched_imp:save:", "schedule.import.save"),
    ("sched_imp:replace:ok", "schedule.import.replace.confirm"),
    ("sched_imp:replace:cancel", "schedule.import.replace.cancel"),
    ("sched_imp:replace", "schedule.import.replace"),
    ("sched_imp:discard:ok", "schedule.import.discard.confirm"),
    ("sched_imp:discard:cancel", "schedule.import.discard.cancel"),
    ("sched_imp:discard", "schedule.import.discard"),
    ("sched_imp:cancel", "schedule.import.cancel"),
    ("search:cancel", "search.cancel"),
    ("search:new", "search.new"),
    ("search:back", "nav.back"),
    ("notif:open_list", "notifications.open_list"),
    ("notif:toggle_enabled", "notifications.toggle"),
    ("notif:toggle_overdue", "notifications.overdue"),
    ("notif:time_custom", "notifications.time.custom"),
    ("notif:set_time:", "notifications.time.set"),
    ("notif:set_tz:", "notifications.timezone.set"),
    ("notif:time", "notifications.time"),
    ("notif:tz", "notifications.timezone"),
    ("notif:lead_days", "notifications.days"),
    ("notif:day:", "notifications.days"),
    ("notif:open", "notifications.open"),
    ("grp:qr", "group.qr"),
    ("grp:members", "group.members.open"),
    ("grp:settings", "group.settings"),
    ("sperm:", "group.permission.toggle"),
    ("mperm:", "group.permission.toggle"),
    ("mkick:", "group.member.kick"),
    ("sowner:", "group.owner.transfer"),
    ("spolicy:", "group.policy.toggle"),
    ("grp:leave", "group.leave"),
    ("leave:confirm", "group.leave.confirm"),
    ("leave:cancel", "group.leave.cancel"),
    ("grp:back", "group.back"),
    ("notif:open", "notifications.open"),
    ("perm:", "members.permission"),
    ("policy:", "members.policy"),
)

_VK_COMMAND_ACTIONS = {
    "onboarding:create": ActionID.ONBOARDING_CREATE,
    "onboarding:create:confirm": ActionID.ONBOARDING_CREATE_CONFIRM,
    "onboarding:create:cancel": ActionID.ONBOARDING_CREATE_CANCEL,
    "onboarding:join": ActionID.ONBOARDING_JOIN,
    "onboarding:join:cancel": ActionID.ONBOARDING_JOIN_CANCEL,
    "hw:card": "homework.open",
    "hw:back": "homework.card.back",
    "hw:add": "homework.add",
    "homework.add.start": ActionID.HOMEWORK_ADD_START,
    "homework.add.preview.confirm": ActionID.HOMEWORK_ADD_PREVIEW_CONFIRM,
    "homework.add.preview.duplicate.force": ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_FORCE,
    "homework.add.preview.duplicate.skip": ActionID.HOMEWORK_ADD_PREVIEW_DUPLICATE_SKIP,
    "homework.add.preview.clarify": ActionID.HOMEWORK_ADD_PREVIEW_CLARIFY,
    "homework.add.preview.cancel": ActionID.HOMEWORK_ADD_PREVIEW_CANCEL,
    "homework.add.preview.scope": ActionID.HOMEWORK_ADD_PREVIEW_SCOPE,
    "homework.add.manual.subject": ActionID.HOMEWORK_ADD_MANUAL_SUBJECT,
    "homework.add.manual.description": ActionID.HOMEWORK_ADD_MANUAL_DESCRIPTION,
    "homework.add.manual.deadline.none": ActionID.HOMEWORK_ADD_MANUAL_DEADLINE_NONE,
    "homework.add.manual.deadline": ActionID.HOMEWORK_ADD_MANUAL_DEADLINE,
    "hw:toggle": "homework.toggle",
    "hw:files": "homework.files",
    "hw:files_back": "nav.back",
    "hw:files_del": "homework.files",
    "hw:files_add": "homework.files.add",
    "hw:edit": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.start": ActionID.HOMEWORK_EDIT_START,
    "homework.edit.preview.apply": ActionID.HOMEWORK_EDIT_PREVIEW_APPLY,
    "homework.edit.preview.clarify": ActionID.HOMEWORK_EDIT_PREVIEW_CLARIFY,
    "homework.edit.preview.back": ActionID.HOMEWORK_EDIT_PREVIEW_BACK,
    "homework.edit.preview.cancel": ActionID.HOMEWORK_EDIT_PREVIEW_CANCEL,
    "homework.edit.manual": ActionID.HOMEWORK_EDIT_MANUAL,
    "homework.edit.manual.subject": ActionID.HOMEWORK_EDIT_MANUAL_SUBJECT,
    "homework.edit.manual.description": ActionID.HOMEWORK_EDIT_MANUAL_DESCRIPTION,
    "homework.edit.manual.deadline.none": ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE_NONE,
    "homework.edit.manual.deadline": ActionID.HOMEWORK_EDIT_MANUAL_DEADLINE,
    "hw:delete": "homework.delete",
    "hw:delete_yes": "homework.delete.confirm",
    "hw:delete_no": "homework.delete.cancel",
    "hw:list": "homework.list",
    "hw:sort": "homework.sort",
    "hw:archive": "homework.archive",
    "hw:edit_subject": "homework.edit.subject",
    "hw:edit_description": "homework.edit.description",
    "hw:edit_deadline": "homework.edit.deadline",
    "hw:edit_attachments": "homework.files",
    "hw:edit_back": "homework.back",
    "hw:edit_cancel": "homework.edit.cancel",
    "hw:search_cancel": "search.cancel",
    "search:new": "search.new",
    "search:back": "nav.back",
    "search:cancel": "search.cancel",
    "hw:draft_confirm": "homework.draft.confirm",
    "hw:draft_clarify": "homework.draft.clarify",
    "hw:draft_cancel": "homework.draft.cancel",
    "hw:draft_dup_skip": "homework.draft.duplicate_skip",
    "hw:draft_scope": "homework.draft.scope",
    "sched:view": "schedule.view",
    "sched:scope": "schedule.scope",
    "sched:page": "schedule.page",
    "sched:back": "nav.back",
    "sched:cfg": "schedule.settings",
    "sched:cfg_scope": "schedule.settings.scope",
    "sched:copy": "schedule.copy",
    "sched:clear": "schedule.clear",
    "sched:clear_ok": "schedule.clear.confirm",
    "sched:clear_cancel": "schedule.clear.cancel",
    "sched:edit": "schedule.edit",
    "sched:eday": "schedule.edit.day",
    "sched:del": "schedule.delete",
    "sched:del_ok": "schedule.delete.confirm",
    "sched:del_cancel": ActionID.SCHEDULE_DELETE_CANCEL,
    "sched:add": "schedule.add",
    "sched:add_cancel": "schedule.add.cancel",
    "sched:wtype": "schedule.add.week_type",
    "sched:fill": "schedule.fill",
    "sched:fill_confirm": "schedule.fill.confirm",
    "sched:fill_cancel": "schedule.fill.cancel",
    "sched:mode": "schedule.mode",
    "sched:mode_open": "schedule.mode.open",
    "sched:mode_cancel": "nav.back",
    "sched:mode_weekly": "schedule.mode",
    "sched:parity": "schedule.parity",
    "sched:parity_cancel": "nav.back",
    "sched:imp_start": "schedule.import",
    "sched:import": "schedule.import",
    "sched:import_scope": "schedule.import.scope",
    "sched:confirm": "schedule.import.save",
    "sched:replace": "schedule.import.replace",
    "sched:replace_ok": "schedule.import.replace.confirm",
    "sched:replace_cancel": "schedule.import.replace.cancel",
    "sched:discard": "schedule.import.discard",
    "sched:discard_ok": "schedule.import.discard.confirm",
    "sched:discard_cancel": "schedule.import.discard.cancel",
    "sched:cancel": "schedule.import.cancel",
    "group:qr": "group.qr",
    "group:members": "group.members.open",
    "group:settings": "group.settings",
    "group:leave": "group.leave",
    "group:back": "group.back",
    "leave:confirm": "group.leave.confirm",
    "leave:cancel": "group.leave.cancel",
    "section:notifications": "notifications.open",
    "members:perm": "members.permission",
    "members:policy": "members.policy",
    "members:kick": "group.member.kick",
    "members:kick_confirm": "group.member.kick",
    "settings:owner": "group.owner.transfer",
    "settings:owner_pick": "group.owner.transfer",
    "settings:owner_confirm": "group.owner.transfer",
    "settings:perm": "members.permission",
    "settings:policy": "members.policy",
    "notif:open": "notifications.open",
    "notif:toggle": "notifications.toggle",
    "notif:overdue": "notifications.overdue",
    "notif:lead_days": "notifications.days",
    "notif:day": "notifications.days",
    "notif:time": "notifications.time",
    "notif:time_custom": "notifications.time.custom",
    "notif:time_set": "notifications.time.set",
    "notif:tz": "notifications.timezone",
    "notif:tz_page": "notifications.timezone",
    "notif:tz_set": "notifications.timezone.set",
}


def _canonical(value: str | None) -> str | None:
    """Старый логический ID стенда → Action ID каталога (или None)."""
    return canonical_action(value) if value else None


def _tg_action(label: str, callback_data: str | None) -> str | None:
    """TG: смысл берём из callback_data, подпись — только запасной вариант.

    Подпись ненадёжна: «✅ 2. Задание» — это переключатель в списке, а не
    кнопка «Отметить выполненным».
    """
    data = callback_data or ""
    for prefix, mapped in _TG_CALLBACK_ACTIONS:
        if data.startswith(prefix):
            return _canonical(mapped)
    return _canonical(_action_from_label(label))


def _vk_action(label: str, action: dict) -> str | None:
    """VK: смысл берём из payload, подпись — только для `hw:list` и текста."""
    if action.get("type") == "open_app":
        return _canonical("app:open")
    if action.get("type") == "text":
        return _canonical("menu:" + _normalize(label))

    import json

    try:
        payload = json.loads(action.get("payload") or "{}")
    except ValueError:
        payload = {}
    command = str(payload.get("command") or "")

    if command in {"sched:scope", "sched:cfg_scope"}:
        if str(payload.get("scope") or "") == "personal":
            return ActionID.SCHEDULE_SCOPE_PERSONAL
        return ActionID.SCHEDULE_SCOPE_GROUP
    if command == "sched:mode":
        if str(payload.get("mode") or "") == "weekly":
            return ActionID.SCHEDULE_MODE_WEEKLY
        return ActionID.SCHEDULE_MODE_BIWEEKLY
    if command == "sched:mode_weekly":
        return ActionID.SCHEDULE_MODE_WEEKLY

    if command == "hw:list":
        # Одна команда на пагинацию и «К списку»: различаем по подписи.
        value = label.strip()
        low = _normalize(value)
        if "списк" in low:
            return _canonical("homework.back")
        if value in ("◀", "▶"):
            return ActionID.LIST_PREV_PAGE if value == "◀" else ActionID.LIST_NEXT_PAGE
        if value.startswith("🗄") or low.startswith("📋 актуальные"):
            return _canonical("homework.archive")
        return _canonical("homework.list")

    if command == "search:page":
        value = label.strip()
        if value in ("◀", "▶"):
            return ActionID.LIST_PREV_PAGE if value == "◀" else ActionID.LIST_NEXT_PAGE
        return ActionID.LIST_NEXT_PAGE

    mapped = _VK_COMMAND_ACTIONS.get(command)
    if mapped is not None:
        return _canonical(mapped)
    return _canonical(_action_from_label(label))



def _tg_screen(record: dict) -> Screen:
    markup = record.get("reply_markup")
    labels: list[str] = []
    actions: set[str] = set()
    if isinstance(markup, ReplyKeyboardMarkup):
        for row in markup.keyboard:
            for button in row:
                labels.append(button.text)
                actions.add(canonical_action("menu:" + _normalize(button.text)))
    elif isinstance(markup, InlineKeyboardMarkup):
        for row in markup.inline_keyboard:
            for button in row:
                labels.append(button.text)
                action = _tg_action(button.text, button.callback_data)
                if action is not None:
                    actions.add(action)
    return Screen(
        text=record.get("text") or "",
        buttons=tuple(labels),
        actions=frozenset(actions),
        kind=record.get("method") or "message",
    )


def _vk_screen(text: str, keyboard: dict | None) -> Screen:
    labels: list[str] = []
    actions: set[str] = set()
    for row in (keyboard or {}).get("buttons", []):
        for button in row:
            action = button.get("action") or {}
            label = str(action.get("label") or "")
            labels.append(label)
            mapped = _vk_action(label, action)
            if mapped is not None:
                actions.add(mapped)
    return Screen(
        text=text or "",
        buttons=tuple(labels),
        actions=frozenset(actions),
        kind="message",
    )


# ---------------------------------------------------------------------------
# Заглушка бэкенда (bot.api_client)
# ---------------------------------------------------------------------------


def _copy_item(item: dict) -> dict:
    return {
        **item,
        "attachments": [dict(entry) for entry in item.get("attachments") or []],
        "completed_by": list(item.get("completed_by") or []),
    }


class FakeBackend:
    """Общий in-memory бэкенд для обоих ботов: ни HTTP, ни БД."""

    def __init__(self) -> None:
        self.group = dict(GROUP)
        self.members = [dict(member) for member in MEMBERS]
        self.items = [_copy_item(item) for item in HOMEWORK_ITEMS]
        self.entries = [dict(entry) for entry in SCHEDULE_ENTRIES]
        self.notifications = dict(NOTIFICATION_SETTINGS)
        self.saved: list[dict] = []
        self.failures: dict[str, ApiError] = {}
        self.calls: list[tuple[str, dict]] = []

    def fail(self, name: str, status_code: int = 503) -> None:
        self.failures[name] = ApiError(status_code, "stub failure")

    def reset_items(self) -> None:
        """Сбросить задания: отметки меняются, а тесты сравнивают ботов."""
        self.items = [_copy_item(item) for item in HOMEWORK_ITEMS]

    def _enter(self, name: str, **kwargs) -> None:
        self.calls.append((name, kwargs))
        error = self.failures.get(name)
        if error is not None:
            raise error

    async def register_user(
        self, user_id, full_name=None, *, platform="telegram", **kwargs
    ):
        self._enter("register_user", platform=platform)
        return None

    async def update_profile(self, user_id, **kwargs):
        self._enter("update_profile")
        return None

    async def get_my_group(self, user_id, *, platform="telegram", **kwargs):
        self._enter("get_my_group", platform=platform)
        if self.group is None:
            return None
        return dict(self.group)

    async def list_members(self, user_id, *, platform="telegram", **kwargs):
        self._enter("list_members", platform=platform)
        return [dict(member) for member in self.members]

    async def create_group(
        self, user_id, full_name=None, *, name=None, platform="telegram", **kwargs
    ):
        self._enter("create_group", platform=platform)
        if self.group is not None:
            raise ApiError(409, "already in group")
        self.group = dict(GROUP)
        return dict(self.group)

    async def join_group(
        self,
        user_id,
        full_name=None,
        invite_code="",
        *,
        platform="telegram",
        **kwargs,
    ):
        self._enter(
            "join_group", platform=platform, invite_code=invite_code
        )
        self.group = dict(GROUP)
        return dict(self.group)

    async def leave_group(self, user_id, *, platform="telegram", **kwargs):
        self._enter("leave_group", platform=platform)
        if self.group is None:
            return False
        self.group = None
        return True

    async def list_homework(
        self,
        user_id,
        include_archived=False,
        sort_by=None,
        scope=None,
        *,
        platform="telegram",
        **kwargs,
    ):
        self._enter(
            "list_homework",
            platform=platform,
            include_archived=include_archived,
            sort_by=sort_by,
            scope=scope,
        )
        return [_copy_item(item) for item in self.items]

    async def get_homework(self, user_id, homework_id, *, platform="telegram", **kwargs):
        self._enter("get_homework", platform=platform, homework_id=homework_id)
        for item in self.items:
            if item["id"] == homework_id:
                return _copy_item(item)
        return None

    async def draft_homework(
        self,
        user_id,
        raw_text,
        clarifications=None,
        scope="group",
        *,
        platform="telegram",
        **kwargs,
    ):
        """LLM-разбор подменён детерминированными правилами.

        Уточнение меняет предмет на «Физика», слово «дубликат» включает
        сценарий дубликата — этого достаточно, чтобы проверить экраны обоих
        ботов без сети и LLM.
        """
        clarifications = list(clarifications or [])
        self._enter(
            "draft_homework",
            platform=platform,
            raw_text=raw_text,
            clarifications=clarifications,
            scope=scope,
        )
        lowered = (raw_text or "").casefold()
        is_duplicate = "дубликат" in lowered
        subject = "Физика" if clarifications else "Математика"
        return {
            "subject": subject,
            "description": raw_text,
            "deadline": DEADLINE.isoformat(),
            "deadline_from_schedule": False,
            "needs_clarification": False,
            "clarification_question": None,
            "is_duplicate": is_duplicate,
            "duplicate_of_id": 5 if is_duplicate else None,
            "duplicate_description": (
                "Параграф 12, задачи 3-5" if is_duplicate else None
            ),
        }

    async def draft_homework_edit(
        self,
        user_id,
        homework_id,
        raw_text,
        clarifications=None,
        *,
        platform="telegram",
        **kwargs,
    ):
        """LLM-правка подменена правилами: «срок», «физика», «уточни»."""
        clarifications = list(clarifications or [])
        self._enter(
            "draft_homework_edit",
            platform=platform,
            homework_id=homework_id,
            raw_text=raw_text,
            clarifications=clarifications,
        )
        item = next(
            (entry for entry in self.items if entry["id"] == homework_id), None
        )
        if item is None:
            raise ApiError(404, "not found")
        lowered = (raw_text or "").casefold()
        if "уточни" in lowered and not clarifications:
            return {
                "homework_id": homework_id,
                "fields": [],
                "has_changes": False,
                "needs_clarification": True,
                "clarification_question": "На какую дату перенести срок?",
            }
        fields: list[dict] = []
        if "ничего" in lowered or "не меня" in lowered:
            pass
        else:
            if "физика" in lowered:
                fields.append(
                    {
                        "field": "subject",
                        "before": item.get("subject"),
                        "after": "Физика",
                    }
                )
            if "срок" in lowered:
                fields.append(
                    {
                        "field": "deadline",
                        "before": item.get("deadline"),
                        "after": (TODAY + timedelta(days=7)).isoformat(),
                    }
                )
            if not fields:
                fields.append(
                    {
                        "field": "description",
                        "before": item.get("description"),
                        "after": raw_text,
                    }
                )
        return {
            "homework_id": homework_id,
            "fields": fields,
            "has_changes": bool(fields),
            "needs_clarification": False,
            "clarification_question": None,
        }

    async def save_homework(
        self,
        user_id,
        raw_text,
        subject,
        description,
        deadline,
        duplicate_of_id=None,
        attachments=None,
        deadline_from_schedule=False,
        scope="group",
        *,
        platform="telegram",
        **kwargs,
    ):
        attachments = [dict(entry) for entry in (attachments or [])]
        self._enter(
            "save_homework",
            platform=platform,
            raw_text=raw_text,
            subject=subject,
            description=description,
            deadline=deadline,
            duplicate_of_id=duplicate_of_id,
            attachments=attachments,
            deadline_from_schedule=deadline_from_schedule,
            scope=scope,
        )
        self.saved.append(
            {
                "subject": subject,
                "description": description,
                "deadline": deadline,
                "attachments": attachments,
                "scope": scope,
                "platform": platform,
            }
        )
        return {
            "id": 100 + len(self.saved),
            "subject": subject,
            "description": description,
            "deadline": deadline,
            "deadline_from_schedule": deadline_from_schedule,
            "is_duplicate": False,
            "is_personal": scope == "personal",
            "can_edit": True,
            "attachments": [],
            "completed_by": [],
        }

    async def search_homework(self, user_id, query, *, platform="telegram", **kwargs):
        self._enter("search_homework", platform=platform, query=query)
        needle = (query or "").casefold()
        found = []
        for item in self.items:
            haystack = f"{item.get('subject') or ''} {item.get('description') or ''}"
            if needle in haystack.casefold():
                found.append(_copy_item(item))
        return found

    async def toggle_completion(
        self, homework_id, user_id, *, platform="telegram", **kwargs
    ):
        self._enter("toggle_completion", platform=platform, homework_id=homework_id)
        completed = False
        for item in self.items:
            if item["id"] != homework_id:
                continue
            completed_by = list(item.get("completed_by") or [])
            if user_id in completed_by:
                completed_by.remove(user_id)
            else:
                completed_by.append(user_id)
            item["completed_by"] = completed_by
            item["completed"] = user_id in completed_by
            completed = bool(item["completed"])
        return {"id": homework_id, "completed": completed}

    async def update_homework(
        self, user_id, homework_id, fields, *, platform="telegram", **kwargs
    ):
        fields = dict(fields)
        self._enter(
            "update_homework",
            platform=platform,
            homework_id=homework_id,
            fields=fields,
        )
        for item in self.items:
            if item["id"] == homework_id:
                item.update(
                    {
                        key: value
                        for key, value in fields.items()
                        if value is not None
                    }
                )
                return _copy_item(item)
        return None

    async def delete_homework(
        self, user_id, homework_id, *, platform="telegram", **kwargs
    ):
        self._enter("delete_homework", platform=platform, homework_id=homework_id)
        before = len(self.items)
        self.items = [item for item in self.items if item["id"] != homework_id]
        return len(self.items) < before

    async def add_attachment(
        self, user_id, homework_id, attachment, *, platform="telegram", **kwargs
    ):
        self._enter(
            "add_attachment", platform=platform, homework_id=homework_id
        )
        for item in self.items:
            if item["id"] == homework_id:
                item.setdefault("attachments", []).append(
                    {
                        "id": 1000 + len(item["attachments"]),
                        "file_type": "document",
                        "mime_type": "application/pdf",
                        "file_size": 1024,
                        "telegram_file_id": None,
                        "vk_file_id": None,
                    }
                )
                return _copy_item(item)
        return None

    async def delete_attachment(
        self, user_id, attachment_id, *, platform="telegram", **kwargs
    ):
        self._enter(
            "delete_attachment", platform=platform, attachment_id=attachment_id
        )
        removed = False
        for item in self.items:
            attachments = item.get("attachments") or []
            filtered = [
                entry for entry in attachments if entry["id"] != attachment_id
            ]
            if len(filtered) != len(attachments):
                item["attachments"] = filtered
                removed = True
        return removed

    async def download_attachment(
        self, user_id, attachment_id, *, platform="telegram", **kwargs
    ):
        self._enter(
            "download_attachment", platform=platform, attachment_id=attachment_id
        )
        return b"%PDF-1.4 fake", "application/pdf"

    async def set_member_permission(
        self,
        requester_id,
        target_id,
        can_post,
        *,
        platform="telegram",
        target_platform=None,
        **kwargs,
    ):
        self._enter(
            "set_member_permission",
            platform=platform,
            target_platform=target_platform,
            target_id=target_id,
            can_post=can_post,
        )
        for member in self.members:
            member_id = member.get(
                "vk_user_id"
                if (target_platform or platform) == "vk"
                else "telegram_user_id"
            )
            if member_id == target_id:
                member["can_post"] = can_post
        return {"ok": True}

    async def set_policy(self, user_id, policy, *, platform="telegram", **kwargs):
        self._enter("set_policy", platform=platform, policy=policy)
        self.group["posting_policy"] = policy
        return dict(self.group)

    async def list_schedule(self, user_id, scope="effective", *, platform="telegram", **kwargs):
        self._enter("list_schedule", platform=platform, scope=scope)
        return [dict(entry) for entry in self.entries]

    async def add_schedule_entry(
        self,
        user_id,
        weekday,
        subject,
        week_type="every",
        scope="group",
        *,
        platform="telegram",
        **kwargs,
    ):
        self._enter(
            "add_schedule_entry",
            platform=platform,
            weekday=weekday,
            subject=subject,
            week_type=week_type,
            scope=scope,
        )
        entry = {
            "id": max((item["id"] for item in self.entries), default=0) + 1,
            "weekday": weekday,
            "subject": subject,
            "week_type": week_type,
            "lesson_number": None,
            "lesson_time": None,
            "room": None,
            "teacher": None,
        }
        self.entries.append(entry)
        return dict(entry)

    async def delete_schedule_entry(
        self, user_id, entry_id, scope="group", *, platform="telegram", **kwargs
    ):
        self._enter(
            "delete_schedule_entry",
            platform=platform,
            entry_id=entry_id,
            scope=scope,
        )
        self.entries = [entry for entry in self.entries if entry.get("id") != entry_id]
        return {"ok": True}

    async def set_schedule_mode(
        self,
        user_id,
        schedule_mode,
        current_week_parity=None,
        *,
        platform="telegram",
        **kwargs,
    ):
        self._enter(
            "set_schedule_mode",
            platform=platform,
            schedule_mode=schedule_mode,
            current_week_parity=current_week_parity,
        )
        parity = current_week_parity if schedule_mode == "biweekly" else None
        self.group["schedule_mode"] = schedule_mode
        self.group["current_week_parity"] = parity
        return {"schedule_mode": schedule_mode, "current_week_parity": parity}

    async def copy_personal_schedule(self, user_id, *, platform="telegram", **kwargs):
        self._enter("copy_personal_schedule", platform=platform)
        self.group["has_personal_schedule"] = True
        return [dict(entry) for entry in self.entries]

    async def clear_personal_schedule(self, user_id, *, platform="telegram", **kwargs):
        self._enter("clear_personal_schedule", platform=platform)
        self.group["has_personal_schedule"] = False
        return {"ok": True}

    async def draft_schedule(
        self,
        user_id,
        scope="group",
        *,
        raw_text=None,
        file_base64=None,
        filename=None,
        mime_type=None,
        fixed_weekday=None,
        files=None,
        platform="telegram",
        **kwargs,
    ):
        self._enter(
            "draft_schedule",
            platform=platform,
            scope=scope,
            raw_text=raw_text,
            fixed_weekday=fixed_weekday,
        )
        weekday = fixed_weekday if isinstance(fixed_weekday, int) else 0
        subjects: list[str] = []
        for chunk in (raw_text or "").replace("\n", ",").split(","):
            value = chunk.strip()
            if value:
                subjects.append(value)
        slots = [
            {
                "weekday": weekday,
                "subject": subject,
                "week_type": "every",
                "is_new_subject": False,
            }
            for subject in subjects
        ]
        return {
            "slots": slots,
            "new_subjects": [],
            "schedule_mode": self.group.get("schedule_mode") or "weekly",
        }

    async def bulk_save_schedule(
        self,
        user_id,
        slots,
        *,
        scope="group",
        replace=False,
        platform="telegram",
        **kwargs,
    ):
        slots = [dict(slot) for slot in slots]
        self._enter(
            "bulk_save_schedule",
            platform=platform,
            scope=scope,
            replace=replace,
            slots=slots,
        )
        if replace:
            self.entries = []
        next_id = max((entry["id"] for entry in self.entries), default=0)
        for slot in slots:
            next_id += 1
            self.entries.append(
                {
                    "id": next_id,
                    "weekday": slot.get("weekday"),
                    "subject": slot.get("subject"),
                    "week_type": slot.get("week_type") or "every",
                    "lesson_number": slot.get("lesson_number"),
                    "lesson_time": slot.get("lesson_time"),
                    "room": slot.get("room"),
                    "teacher": slot.get("teacher"),
                }
            )
        return [dict(entry) for entry in self.entries]

    async def get_notification_settings(self, user_id, *, platform="telegram", **kwargs):
        self._enter("get_notification_settings", platform=platform)
        return dict(self.notifications)

    async def update_notification_settings(
        self, user_id, fields, *, platform="telegram", **kwargs
    ):
        fields = dict(fields)
        self._enter(
            "update_notification_settings",
            platform=platform,
            fields=fields,
        )
        self.notifications.update(fields)
        if "timezone_offset_minutes" in fields:
            # Как бэкенд: ручной пояс включает ручной режим, флаг не нужен.
            self.notifications["timezone_is_manual"] = True
        return dict(self.notifications)

    def install(self, monkeypatch) -> None:
        for name in (
            "register_user",
            "update_profile",
            "get_my_group",
            "list_members",
            "create_group",
            "join_group",
            "leave_group",
            "list_homework",
            "get_homework",
            "draft_homework",
            "draft_homework_edit",
            "save_homework",
            "search_homework",
            "toggle_completion",
            "update_homework",
            "delete_homework",
            "add_attachment",
            "delete_attachment",
            "download_attachment",
            "set_member_permission",
            "set_policy",
            "list_schedule",
            "add_schedule_entry",
            "delete_schedule_entry",
            "set_schedule_mode",
            "copy_personal_schedule",
            "clear_personal_schedule",
            "draft_schedule",
            "bulk_save_schedule",
            "get_notification_settings",
            "update_notification_settings",
        ):
            monkeypatch.setattr(api_client, name, getattr(self, name))


# ---------------------------------------------------------------------------
# Транспорты
# ---------------------------------------------------------------------------


class TgTransport:
    """Настоящий `Dispatcher` TG-бота + перехват методов Telegram."""

    def __init__(self, dp) -> None:
        self.dp = dp
        self.session = FakeSession()
        self.bot = Bot(token="42:TEST", session=self.session)

    def _drain(self, sent_from: int, edits_from: int) -> list[Screen]:
        screens = [_tg_screen(record) for record in self.session.sent[sent_from:]]
        screens.extend(
            _tg_screen(record) for record in self.session.edits[edits_from:]
        )
        return screens

    async def message(self, text: str, **extra) -> list[Screen]:
        sent_from, edits_from = len(self.session.sent), len(self.session.edits)
        await feed_message(self.dp, self.bot, text, USER_ID, **extra)
        return self._drain(sent_from, edits_from)

    async def callback(self, data: str, message_id: int = 1) -> list[Screen]:
        sent_from, edits_from = len(self.session.sent), len(self.session.edits)
        await feed_callback(self.dp, self.bot, data, USER_ID, message_id=message_id)
        return self._drain(sent_from, edits_from)


class FakeProfiles:
    """Заглушка синхронизации профиля VK."""

    async def register(self, user_id: int) -> dict:
        return {"first_name": "Иван"}

    async def sync(self, user_id: int, profile: dict | None = None) -> None:
        return None

    async def full_name(self, user_id: int) -> str:
        return USER_NAME


class FakeVkApi:
    """Заглушка VK API: вложения не скачиваются по-настоящему."""

    async def download_bytes(self, url: str) -> bytes:
        return b"file-bytes"


class FakeVkBot:
    """Заглушка `VkBot`: записывает исходящие сообщения как `Screen`."""

    def __init__(self) -> None:
        self.fsm = Fsm()
        self.profiles = FakeProfiles()
        self.api = FakeVkApi()
        self.vk_app_id = None
        # VK_GROUP_ID в паритетном стенде не задан: ссылка приглашения
        # остаётся общей (из ответа бэкенда), иначе линии экранов разойдутся
        # из-за платформенных URL — это разрешённое различие транспортов.
        self.group_id = None
        self.screens: list[Screen] = []

    async def send(self, peer_id, text, keyboard=None, attachment=None):
        self.screens.append(_vk_screen(text, keyboard))

    async def send_long(self, peer_id, text, keyboard=None, attachment=None):
        self.screens.append(_vk_screen(text, keyboard))

    async def send_main_menu(self, peer_id, text):
        self.screens.append(_vk_screen(text, main_keyboard(self.vk_app_id)))

    async def edit(self, callback, text, keyboard=None):
        self.screens.append(_vk_screen(text, keyboard))


class VkTransport:
    """Настоящий диспетчер VK-бота + заглушка `VkBot`."""

    def __init__(self) -> None:
        self.bot = FakeVkBot()
        self.result: dict | None = None

    async def message(self, text: str, raw: dict | None = None) -> list[Screen]:
        start = len(self.bot.screens)
        await dispatch_message(
            self.bot,
            VkMessage(
                user_id=USER_ID,
                peer_id=USER_ID,
                text=text,
                message_id=1,
                raw=raw or {},
            ),
        )
        return self.bot.screens[start:]

    async def callback(self, command: str, **payload) -> list[Screen]:
        start = len(self.bot.screens)
        self.result = await dispatch_callback(
            self.bot,
            VkCallback(
                user_id=USER_ID,
                peer_id=USER_ID,
                event_id="event-1",
                payload={"command": command, **payload},
                conversation_message_id=1,
            ),
        )
        return self.bot.screens[start:]


# ---------------------------------------------------------------------------
# Помощники сравнения
# ---------------------------------------------------------------------------


def screen_with(screens: list[Screen], *needles: str) -> Screen:
    """Последний экран, содержащий все подстроки (по нормализованному тексту)."""
    for screen in reversed(screens):
        haystack = _normalize(screen.plain)
        if all(_normalize(needle) in haystack for needle in needles):
            return screen
    raise AssertionError(
        "Не найден экран с "
        f"{needles!r}; показано: {[screen.plain for screen in screens]!r}"
    )


def contains(screen: Screen, *needles: str) -> None:
    haystack = _normalize(screen.plain)
    for needle in needles:
        assert _normalize(needle) in haystack, (
            f"Экран не содержит {needle!r}:\n{screen.plain}"
        )


def actions_of(screens: list[Screen]) -> set[str]:
    result: set[str] = set()
    for screen in screens:
        result |= set(screen.actions)
    return result


def has_actions(screens: list[Screen], expected: set[str]) -> None:
    got = actions_of(screens)
    missing = expected - got
    assert not missing, f"Нет действий {sorted(missing)}; доступны {sorted(got)}"


__all__ = [
    "DEADLINE",
    "FakeBackend",
    "Screen",
    "TgTransport",
    "TODAY",
    "USER_ID",
    "VkTransport",
    "actions_of",
    "contains",
    "has_actions",
    "screen_with",
]
