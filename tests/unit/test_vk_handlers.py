"""Юнит-тесты диспетчера и сценариев VK-бота (Шаг 27.3).

Бэкенд подменяется функциями `bot.api_client`, VK API — заглушкой `FakeApi`.
Сценарии прогоняются через настоящий диспетчер: команды, нижнее меню, FSM и
callback-payload проверяются как в процессе Long Poll.
"""

from __future__ import annotations

import json

import pytest

from bot import api_client
from bot.api_client import ApiError
from vk_bot import formatting
from vk_bot.bot import VkBot
from vk_bot.fsm import Fsm
from vk_bot.handlers import dispatch_callback, dispatch_message
from vk_bot.keyboards import BTN_GROUP
from vk_bot.longpoll import VkCallback, VkMessage

STATUS = {
    "id": 1,
    "name": "11А",
    "invite_code": "ABC1234",
    "invite_link": "https://t.me/miracle_bot?start=join_ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}

MEMBERS = [
    {
        "telegram_user_id": 3002,
        "first_name": "Иван",
        "is_owner": True,
        "can_post": True,
    },
    {
        "telegram_user_id": 3003,
        "first_name": "Пётр",
        "is_owner": False,
        "can_post": False,
    },
    {
        "vk_user_id": 2002,
        "first_name": "Ваня",
        "is_owner": False,
        "can_post": True,
    },
]


class FakeApi:
    """Заглушка VK API для QR: запоминает загруженные байты."""

    def __init__(self) -> None:
        self.uploads: list[bytes] = []

    async def upload_photo(self, file_bytes, **kwargs):
        self.uploads.append(file_bytes)
        return "photo1_2"


class FakeProfiles:
    def __init__(self) -> None:
        self.registered: list[int] = []

    async def register(self, user_id: int):
        self.registered.append(user_id)
        return None

    async def full_name(self, user_id: int):
        return "Иван Вконтактов"

    async def sync(self, user_id: int, profile=None) -> None:
        return None


class FakeBot:
    def __init__(self) -> None:
        self.api = FakeApi()
        self.fsm = Fsm()
        self.profiles = FakeProfiles()
        self.vk_app_id = 777
        self.group_id = 555
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.menus: list[str] = []

    async def send(self, peer_id, text, keyboard=None, attachment=None):
        self.sent.append(
            {
                "peer_id": peer_id,
                "text": text,
                "keyboard": keyboard,
                "attachment": attachment,
            }
        )

    async def edit(self, callback, text, keyboard=None):
        self.edits.append(
            {
                "peer_id": callback.peer_id,
                "text": text,
                "keyboard": keyboard,
            }
        )

    async def send_main_menu(self, peer_id, text):
        self.menus.append(text)


def message(
    text: str = "",
    user_id: int = 100,
    payload: dict | None = None,
    ref: str = "",
):
    return VkMessage(
        user_id=user_id,
        peer_id=user_id,
        text=text,
        payload=payload or {},
        ref=ref,
        message_id=1,
    )


def callback(command: str, user_id: int = 100, payload: dict | None = None):
    return VkCallback(
        user_id=user_id,
        peer_id=user_id,
        event_id="ev-1",
        payload={"command": command, **(payload or {})},
        conversation_message_id=33,
    )


@pytest.fixture
def fake_bot() -> FakeBot:
    return FakeBot()


@pytest.fixture
def backend(monkeypatch):
    """Заглушки api_client: записывают вызовы, отдают валидные ответы."""

    calls: dict = {
        "get_my_group": [],
        "list_members": [],
        "create_group": [],
        "join_group": [],
        "leave_group": [],
        "regenerate_invite_code": [],
        "set_policy": [],
        "set_member_permission": [],
        "remove_member": [],
        "transfer_owner": [],
    }
    state: dict = {"status": dict(STATUS), "members": list(MEMBERS)}

    async def get_my_group(user_id, *, platform="telegram"):
        calls["get_my_group"].append((user_id, platform))
        return state["status"]

    async def list_members(user_id, *, platform="telegram"):
        calls["list_members"].append((user_id, platform))
        return state["members"]

    async def create_group(user_id, full_name=None, *, name=None, platform="telegram"):
        calls["create_group"].append((user_id, name, platform))
        return dict(STATUS)

    async def join_group(user_id, full_name=None, invite_code="", *, platform="telegram"):
        calls["join_group"].append((user_id, invite_code, platform))
        return dict(STATUS)

    async def leave_group(user_id, *, platform="telegram"):
        calls["leave_group"].append((user_id, platform))
        return True

    async def regenerate_invite_code(user_id, *, platform="telegram"):
        calls["regenerate_invite_code"].append((user_id, platform))
        return {**state["status"], "invite_code": "NEWCODE"}

    async def set_policy(user_id, policy, *, platform="telegram"):
        calls["set_policy"].append((user_id, policy, platform))
        return state["status"]

    async def set_member_permission(
        requester_id, target_id, can_post, *, platform="telegram", target_platform=None
    ):
        calls["set_member_permission"].append(
            (requester_id, target_id, can_post, platform, target_platform)
        )
        return state["status"]

    async def remove_member(
        requester_id, target_id, *, platform="telegram", target_platform=None
    ):
        calls["remove_member"].append(
            (requester_id, target_id, platform, target_platform)
        )
        state["members"] = [
            member
            for member in state["members"]
            if (
                member.get("vk_user_id")
                if (target_platform or platform) == "vk"
                else member.get("telegram_user_id")
            )
            != target_id
        ]
        return {"removed": True}

    async def transfer_owner(
        requester_id, target_id, *, platform="telegram", target_platform=None
    ):
        calls["transfer_owner"].append(
            (requester_id, target_id, platform, target_platform)
        )
        state["status"] = {**state["status"], "is_owner": False, "can_post": False}
        state["members"] = [
            {**member, "is_owner": member.get("telegram_user_id") == target_id}
            for member in state["members"]
        ]
        return {"transferred": True}

    for name, func in {
        "get_my_group": get_my_group,
        "list_members": list_members,
        "create_group": create_group,
        "join_group": join_group,
        "leave_group": leave_group,
        "regenerate_invite_code": regenerate_invite_code,
        "set_policy": set_policy,
        "set_member_permission": set_member_permission,
        "remove_member": remove_member,
        "transfer_owner": transfer_owner,
    }.items():
        monkeypatch.setattr(api_client, name, func)

    return calls, state


@pytest.mark.anyio
async def test_start_without_group_shows_onboarding(fake_bot, backend):
    calls, state = backend
    state["status"] = None

    await dispatch_message(fake_bot, message("/start"))

    assert calls["get_my_group"] == [(100, "vk")]
    assert fake_bot.profiles.registered == [100]
    assert "нет группы" in fake_bot.sent[0]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.sent[0]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_start_payload_command_starts_bot(fake_bot, backend):
    await dispatch_message(fake_bot, message(payload={"command": "start"}))

    assert fake_bot.profiles.registered == [100]


@pytest.mark.anyio
async def test_start_with_group_shows_status_and_menu(fake_bot, backend):
    await dispatch_message(fake_bot, message("/start"))

    assert fake_bot.sent[0]["text"].startswith("Ваша группа")
    assert "11А" not in fake_bot.sent[0]["text"]
    assert "ABC1234" in fake_bot.sent[0]["text"]
    assert fake_bot.menus


@pytest.mark.anyio
async def test_create_group_creates_without_name_prompt(fake_bot, backend):
    calls, state = backend
    state["status"] = None

    await dispatch_callback(fake_bot, callback("onboarding:create"))
    assert calls["create_group"] == []
    assert "Создать группу? Вы станете её владельцем." in fake_bot.edits[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == ["onboarding:create:confirm", "onboarding:create:cancel"]

    await dispatch_callback(fake_bot, callback("onboarding:create:confirm"))

    assert calls["create_group"] == [(100, None, "vk")]
    assert fake_bot.fsm.get_state(100) is None
    assert fake_bot.edits[-1]["text"].startswith("Ваша группа")
    assert fake_bot.menus


@pytest.mark.anyio
async def test_join_by_command_uses_uppercase_code(fake_bot, backend):
    calls, state = backend
    state["status"] = None

    await dispatch_message(fake_bot, message("/join abc1234"))

    assert calls["join_group"] == [(100, "ABC1234", "vk")]
    assert fake_bot.fsm.get_state(100) is None


@pytest.mark.anyio
async def test_invite_ref_joins_group_without_command(fake_bot, backend):
    calls, state = backend
    state["status"] = None

    await dispatch_message(fake_bot, message("Начать", ref="join_abc1234"))

    assert calls["join_group"] == [(100, "ABC1234", "vk")]
    assert fake_bot.sent[-1]["text"].startswith("Ваша группа")
    assert fake_bot.menus


@pytest.mark.anyio
async def test_invite_ref_ignored_for_group_member(fake_bot, backend):
    calls, _ = backend

    await dispatch_message(fake_bot, message("/start", ref="join_ABC1234"))

    assert calls["join_group"] == []
    assert fake_bot.menus


@pytest.mark.anyio
async def test_join_by_button_then_code(fake_bot, backend):
    calls, state = backend
    state["status"] = None

    await dispatch_callback(fake_bot, callback("onboarding:join"))
    assert fake_bot.fsm.get_state(100) == "waiting_for_code"

    await dispatch_message(fake_bot, message("abc1234"))

    assert calls["join_group"] == [(100, "ABC1234", "vk")]


@pytest.mark.anyio
async def test_join_unknown_code_keeps_state(fake_bot, backend, monkeypatch):
    async def failing_join(*args, **kwargs):
        raise api_client.ApiError(404, "group not found")

    monkeypatch.setattr(api_client, "join_group", failing_join)
    fake_bot.fsm.set_state(100, "waiting_for_code")

    await dispatch_message(fake_bot, message("nope"))

    assert fake_bot.fsm.get_state(100) == "waiting_for_code"
    assert "Код приглашения не найден" in fake_bot.sent[-1]["text"]


@pytest.mark.anyio
async def test_help_and_cancel(fake_bot, backend):
    await dispatch_message(fake_bot, message("/help"))
    assert "Miracle" in fake_bot.menus[-1]

    fake_bot.fsm.set_state(100, "waiting_for_code")
    await dispatch_message(fake_bot, message("Отмена"))
    assert fake_bot.fsm.get_state(100) is None
    # Из ввода кода отмена ведёт в onboarding.start, а не в главное меню.
    assert "нет группы" in fake_bot.sent[-1]["text"]


@pytest.mark.anyio
@pytest.mark.parametrize("command", ["/today", "/import", "/add"])
async def test_removed_vk_only_commands_are_not_commands(fake_bot, command):
    """`/today`, `/import`, `/add` удалены: бот не открывает их экраны.

    Расписание и импорт остаются в разделе «📅 Расписание», добавление ДЗ —
    свободным текстом, как в TG.
    """
    await dispatch_message(fake_bot, message(command))

    assert fake_bot.sent == []
    assert fake_bot.edits == []
    assert fake_bot.menus == [formatting.HELP_TEXT]


@pytest.mark.anyio
@pytest.mark.parametrize("command", ["add:start", "add:scope", "add:save"])
async def test_manual_add_callbacks_are_not_supported(fake_bot, command):
    """Callback-и ручного визарда удалены: добавление только свободным текстом."""
    result = await dispatch_callback(fake_bot, callback(command))

    assert result is None
    assert fake_bot.sent == []
    assert fake_bot.edits == []


@pytest.mark.anyio
async def test_lower_menu_group_button_shows_card(fake_bot, backend):
    await dispatch_message(fake_bot, message(BTN_GROUP))

    text = fake_bot.sent[-1]["text"]
    assert "Участников: 3" in text
    assert "Иван — 👑 владелец" not in text
    assert fake_bot.sent[-1]["keyboard"]["inline"] is True


@pytest.mark.anyio
async def test_members_command_opens_separate_screen(fake_bot, backend):
    await dispatch_message(fake_bot, message("/members"))

    text = fake_bot.sent[-1]["text"]
    assert "Участники группы" in text
    assert "Код приглашения" not in text
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.sent[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == [
        "members:perm",
        "members:kick",
        "members:perm",
        "members:kick",
        "group:back",
    ]


@pytest.mark.anyio
async def test_member_kick_confirm_removes_member(fake_bot, backend):
    calls, _ = backend

    await dispatch_callback(
        fake_bot,
        callback(
            "members:kick",
            payload={"platform": "tg", "user_id": 3003, "page": 0},
        ),
    )
    assert "Удалить участника Пётр из группы?" in fake_bot.edits[-1]["text"]

    result = await dispatch_callback(
        fake_bot,
        callback(
            "members:kick_confirm",
            payload={"platform": "tg", "user_id": 3003, "page": 0},
        ),
    )

    assert calls["remove_member"] == [(100, 3003, "vk", "telegram")]
    assert result == {"type": "show_snackbar", "text": "Участник удалён"}
    assert all(member.get("telegram_user_id") != 3003 for member in _state_members(backend))


def _state_members(backend) -> list[dict]:
    return backend[1]["members"]


@pytest.mark.anyio
async def test_owner_transfer_confirm_updates_card(fake_bot, backend):
    calls, state = backend

    await dispatch_callback(fake_bot, callback("settings:owner"))
    assert "Выберите участника" in fake_bot.edits[-1]["text"]

    await dispatch_callback(
        fake_bot,
        callback(
            "settings:owner_pick",
            payload={"platform": "tg", "user_id": 3003, "page": 0},
        ),
    )
    assert "Передать владение" in fake_bot.edits[-1]["text"]

    result = await dispatch_callback(
        fake_bot,
        callback(
            "settings:owner_confirm",
            payload={"platform": "tg", "user_id": 3003, "page": 0},
        ),
    )

    assert calls["transfer_owner"] == [(100, 3003, "vk", "telegram")]
    assert state["status"]["is_owner"] is False
    assert result == {"type": "show_snackbar", "text": "Владение передано"}
    assert "участник" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_permission_grant_notifies_vk_member(fake_bot, backend):
    await dispatch_callback(
        fake_bot,
        callback(
            "settings:perm",
            payload={"platform": "vk", "user_id": 2002, "can_post": True},
        ),
    )

    notifications = [
        item
        for item in fake_bot.sent
        if item["text"] == "Владелец разрешил вам вести ДЗ группы"
    ]
    assert notifications[-1]["peer_id"] == 2002


@pytest.mark.anyio
async def test_permission_grant_does_not_notify_telegram_member(fake_bot, backend):
    await dispatch_callback(
        fake_bot,
        callback(
            "settings:perm",
            payload={"platform": "tg", "user_id": 3003, "can_post": True},
        ),
    )

    assert all(
        item["text"] != "Владелец разрешил вам вести ДЗ группы"
        for item in fake_bot.sent
    )


@pytest.mark.anyio
async def test_group_qr_uploads_png_and_sends_attachment(fake_bot, backend):
    await dispatch_callback(fake_bot, callback("group:qr"))

    assert len(fake_bot.api.uploads) == 1
    assert fake_bot.api.uploads[0].startswith(b"\x89PNG")
    assert fake_bot.sent[-1]["attachment"] == "photo1_2"
    assert "https://vk.com/write-555?ref=join_ABC1234" in fake_bot.sent[-1]["text"]


@pytest.mark.anyio
async def test_regen_callback_is_not_supported(fake_bot, backend):
    calls, _ = backend

    result = await dispatch_callback(fake_bot, callback("group:regen"))

    assert result is None
    assert calls["regenerate_invite_code"] == []
    assert fake_bot.edits == []


@pytest.mark.anyio
async def test_policy_toggle_calls_backend(fake_bot, backend):
    calls, _ = backend

    result = await dispatch_callback(
        fake_bot,
        callback("settings:policy", payload={"policy": "everyone"}),
    )

    assert calls["set_policy"] == [(100, "everyone", "vk")]
    assert result["type"] == "show_snackbar"


@pytest.mark.anyio
async def test_permission_toggle_keeps_target_platform(fake_bot, backend):
    calls, _ = backend

    await dispatch_callback(
        fake_bot,
        callback(
            "settings:perm",
            payload={
                "platform": "tg",
                "user_id": 3003,
                "can_post": True,
            },
        ),
    )

    assert calls["set_member_permission"] == [
        (100, 3003, True, "vk", "telegram")
    ]


@pytest.mark.anyio
async def test_leave_confirmation_returns_to_onboarding(fake_bot, backend):
    calls, _ = backend

    await dispatch_callback(fake_bot, callback("group:leave"))
    assert "Вы больше не будете видеть" in fake_bot.sent[-1]["text"]
    # Владельцу честно предупреждаем: владение перейдёт или группа удалится.
    assert "владение перейдёт случайному участнику" in fake_bot.sent[-1]["text"]
    assert "группа удалится" in fake_bot.sent[-1]["text"]

    await dispatch_callback(fake_bot, callback("leave:confirm"))

    assert calls["leave_group"] == [(100, "vk")]
    assert "нет группы" in fake_bot.edits[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_leave_cancel_returns_to_source_screen(fake_bot, backend):
    calls, _ = backend

    await dispatch_callback(fake_bot, callback("group:leave"))
    await dispatch_callback(fake_bot, callback("leave:cancel"))

    assert calls["leave_group"] == []
    # Владелец пришёл из настроек — туда и возвращаемся.
    assert "Настройки группы" in fake_bot.edits[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert "group:leave" in commands
    assert "group:back" in commands


@pytest.mark.anyio
async def test_sections_route_to_real_handlers(fake_bot, backend, monkeypatch):
    """Разделы больше не заглушки: диспетчер зовёт хэндлеры модулей."""
    from vk_bot.handlers import homework as homework_module
    from vk_bot.handlers import notifications as notifications_module
    from vk_bot.handlers import schedule as schedule_module

    called: list[str] = []

    async def fake_homework(bot, event):
        called.append("homework")

    async def fake_schedule(bot, event):
        called.append("schedule")

    async def fake_notifications(bot, event):
        called.append("notifications")

    monkeypatch.setattr(homework_module, "handle_homework", fake_homework)
    monkeypatch.setattr(schedule_module, "handle_schedule", fake_schedule)
    monkeypatch.setattr(
        notifications_module, "handle_notifications", fake_notifications
    )

    await dispatch_message(fake_bot, message("/schedule"))
    await dispatch_message(fake_bot, message("/list"))
    await dispatch_message(fake_bot, message("/notifications"))
    await dispatch_callback(fake_bot, callback("section:homework"))
    await dispatch_callback(fake_bot, callback("section:schedule"))
    await dispatch_callback(fake_bot, callback("section:notifications"))

    assert called == [
        "schedule",
        "homework",
        "notifications",
        "homework",
        "schedule",
        "notifications",
    ]


@pytest.mark.anyio
async def test_unknown_text_starts_homework_draft(fake_bot, backend, monkeypatch):
    """Свободный текст вне FSM — черновик ДЗ, как в TG (Шаг 28.2)."""

    async def draft_homework(
        user_id,
        raw_text,
        clarifications=None,
        scope="group",
        *,
        platform="telegram",
    ):
        assert platform == "vk"
        assert raw_text == "привет"
        return {
            "subject": None,
            "description": raw_text,
            "deadline": None,
            "needs_clarification": False,
            "clarification_question": None,
            "is_duplicate": False,
            "duplicate_of_id": None,
            "duplicate_description": None,
        }

    monkeypatch.setattr(api_client, "draft_homework", draft_homework)

    await dispatch_message(fake_bot, message("привет"))

    assert fake_bot.sent[-1]["text"].startswith("Понял так:")
    assert fake_bot.fsm.get_state(100) == "hw_draft_confirm"


# --- LLM-правка существующего ДЗ в VK (Шаг 29.6b) ---

HW_EDIT_ITEM = {
    "id": 7,
    "subject": "Математика",
    "description": "№5, стр. 12",
    "deadline": "2026-12-15",
    "deadline_from_schedule": False,
    "completed_by": [],
    "is_personal": False,
    "can_edit": True,
    "attachments": [],
}

HW_EDIT_DRAFT = {
    "homework_id": 7,
    "fields": [
        {
            "field": "description",
            "before": "№5, стр. 12",
            "after": "№6, стр. 20",
        }
    ],
    "has_changes": True,
    "needs_clarification": False,
    "clarification_question": None,
}


@pytest.fixture
def hw_edit_backend(monkeypatch):
    state = {"item": dict(HW_EDIT_ITEM), "draft": dict(HW_EDIT_DRAFT)}
    calls = {"update": [], "draft_edit": []}

    async def get_homework(user_id, homework_id, *, platform="telegram"):
        return dict(state["item"])

    async def update_homework(
        user_id, homework_id, fields, *, platform="telegram"
    ):
        calls["update"].append((user_id, homework_id, fields))
        state["item"] = {
            **state["item"],
            **{key: value for key, value in fields.items() if value is not None},
        }
        return dict(state["item"])

    async def draft_homework_edit(
        user_id,
        homework_id,
        raw_text,
        clarifications=None,
        *,
        platform="telegram",
    ):
        calls["draft_edit"].append(
            (user_id, homework_id, raw_text, list(clarifications or []))
        )
        return dict(state["draft"])

    async def list_homework(user_id, include_archived=False, sort_by=None, scope=None, *, platform="telegram"):
        return [dict(state["item"])]

    for name, func in {
        "get_homework": get_homework,
        "update_homework": update_homework,
        "draft_homework_edit": draft_homework_edit,
        "list_homework": list_homework,
    }.items():
        monkeypatch.setattr(api_client, name, func)

    return calls, state


@pytest.mark.anyio
async def test_vk_edit_free_text_preview_and_apply(fake_bot, hw_edit_backend):
    calls, state = hw_edit_backend

    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    assert fake_bot.edits[-1]["text"].startswith("Напишите, что изменить")
    assert fake_bot.fsm.get_state(100) == "hw_edit_text"

    await dispatch_message(fake_bot, message("№6, стр. 20"))
    preview = fake_bot.sent[-1]
    assert "Предпросмотр изменений" in preview["text"]
    assert "№5, стр. 12 → №6, стр. 20" in preview["text"]
    assert calls["draft_edit"] == [(100, 7, "№6, стр. 20", [])]
    assert fake_bot.fsm.get_state(100) == "hw_edit_preview"

    await dispatch_callback(
        fake_bot, callback("homework.edit.preview.apply", payload={"id": 7})
    )

    assert calls["update"] == [(100, 7, {"description": "№6, стр. 20"})]
    assert fake_bot.fsm.get_state(100) is None
    assert "📋 Задание" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_vk_edit_no_changes_has_only_back_and_cancel(
    fake_bot, hw_edit_backend
):
    _, state = hw_edit_backend
    state["draft"] = {
        "homework_id": 7,
        "fields": [],
        "has_changes": False,
        "needs_clarification": False,
        "clarification_question": None,
    }

    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    await dispatch_message(fake_bot, message("ничего не меняй"))

    preview = fake_bot.sent[-1]
    assert "Изменений нет." in preview["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in preview["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == [
        "homework.edit.preview.back",
        "homework.edit.preview.cancel",
    ]


@pytest.mark.anyio
async def test_vk_edit_llm_503_falls_back_to_manual(
    fake_bot, hw_edit_backend, monkeypatch
):
    async def failing(*args, **kwargs):
        raise ApiError(503, "unavailable")

    monkeypatch.setattr(api_client, "draft_homework_edit", failing)

    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    await dispatch_message(fake_bot, message("перенеси срок"))

    fallback = fake_bot.sent[-1]
    assert "Не удалось распознать правку" in fallback["text"]
    assert fake_bot.fsm.get_state(100) == "hw_edit_manual"
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fallback["keyboard"]["buttons"]
        for button in row
    ]
    assert commands == [
        "homework.edit.manual.subject",
        "homework.edit.manual.description",
        "homework.edit.manual.deadline",
        "homework.edit.manual.deadline.none",
        "homework.edit.preview.back",
        "homework.edit.preview.cancel",
    ]


@pytest.mark.anyio
async def test_vk_edit_stale_preview_does_not_patch(fake_bot, hw_edit_backend):
    calls, _ = hw_edit_backend

    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    await dispatch_message(fake_bot, message("№6, стр. 20"))
    token = fake_bot.fsm.get_data(100)["edit_token"]

    result = await dispatch_callback(
        fake_bot,
        callback(
            "homework.edit.preview.apply",
            payload={"id": 7, "token": "stale-token"},
        ),
    )

    assert calls["update"] == []
    assert token != "stale-token"
    assert "устарел" in result["text"]


@pytest.mark.anyio
async def test_vk_edit_cancel_returns_to_card(fake_bot, hw_edit_backend):
    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    await dispatch_callback(
        fake_bot, callback("homework.edit.preview.cancel", payload={"id": 7})
    )

    assert fake_bot.fsm.get_state(100) is None
    assert "📋 Задание" in fake_bot.edits[-1]["text"]


@pytest.mark.anyio
async def test_vk_attachment_add_from_card_keeps_list_context(
    fake_bot, monkeypatch
) -> None:
    """После загрузки файла из карточки «Назад» сохраняет контекст списка."""
    calls: list[tuple] = []

    async def get_homework(user_id, homework_id, *, platform="telegram"):
        return dict(HW_EDIT_ITEM)

    async def add_attachment(
        user_id, homework_id, payload, *, platform="telegram"
    ):
        calls.append((user_id, homework_id, platform))
        return {"id": 1, "file_type": "photo"}

    async def download_attachment(api, incoming):
        return {
            "file_type": "photo",
            "file_base64": "Zm9v",
            "filename": "photo_1.jpg",
            "mime_type": "image/jpeg",
        }

    monkeypatch.setattr(api_client, "get_homework", get_homework)
    monkeypatch.setattr(api_client, "add_attachment", add_attachment)
    monkeypatch.setattr("vk_bot.media.download_attachment", download_attachment)

    await dispatch_callback(
        fake_bot,
        callback(
            "hw:files_add",
            payload={
                "id": 7,
                "archive": 1,
                "sort": "subject",
                "page": 2,
                "source": "search",
            },
        ),
    )
    assert fake_bot.fsm.get_state(100) == "hw_edit_attachment"

    raw = {
        "attachments": [
            {
                "type": "photo",
                "photo": {
                    "id": 1,
                    "sizes": [
                        {
                            "url": "https://example.com/p.jpg",
                            "width": 10,
                            "height": 10,
                        }
                    ],
                },
            }
        ]
    }
    await dispatch_message(
        fake_bot,
        VkMessage(user_id=100, peer_id=100, text="", message_id=1, raw=raw),
    )

    assert calls == [(100, 7, "vk")]
    payloads = [
        json.loads(button["action"]["payload"])
        for row in fake_bot.sent[-1]["keyboard"]["buttons"]
        for button in row
    ]
    back = next(
        payload for payload in payloads if payload["command"] == "hw:files_back"
    )
    assert (
        back["archive"],
        back["sort"],
        back["page"],
        back["source"],
    ) == (1, "subject", 2, "search")


@pytest.mark.anyio
async def test_vk_edit_step_cancel_returns_to_card_with_context(
    fake_bot, monkeypatch
) -> None:
    """«Отмена» на шаге добавления файла из карточки — назад в карточку."""
    async def get_homework(user_id, homework_id, *, platform="telegram"):
        return dict(HW_EDIT_ITEM)

    monkeypatch.setattr(api_client, "get_homework", get_homework)

    await dispatch_callback(
        fake_bot,
        callback(
            "hw:files_add",
            payload={
                "id": 7,
                "archive": 1,
                "sort": "subject",
                "page": 2,
                "source": "search",
            },
        ),
    )
    await dispatch_callback(fake_bot, callback("hw:edit_cancel", payload={"id": 7}))

    assert fake_bot.fsm.get_state(100) is None
    assert "📋 Задание" in fake_bot.edits[-1]["text"]
    payloads = [
        json.loads(button["action"]["payload"])
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    files = next(
        payload for payload in payloads if payload["command"] == "hw:files"
    )
    assert (
        files["archive"],
        files["sort"],
        files["page"],
        files["source"],
    ) == (1, "subject", 2, "search")


@pytest.mark.anyio
async def test_vk_edit_step_cancel_returns_to_edit_menu(
    fake_bot, monkeypatch
) -> None:
    """«Отмена» ручного шага правки без контекста карточки — в меню правки."""
    async def get_homework(user_id, homework_id, *, platform="telegram"):
        return dict(HW_EDIT_ITEM)

    monkeypatch.setattr(api_client, "get_homework", get_homework)

    await dispatch_callback(
        fake_bot,
        callback("homework.edit.manual.subject", payload={"id": 7}),
    )
    await dispatch_callback(fake_bot, callback("hw:edit_cancel", payload={"id": 7}))

    assert fake_bot.fsm.get_state(100) is None
    assert "Изменить задание" in fake_bot.edits[-1]["text"]
    commands = [
        json.loads(button["action"]["payload"])["command"]
        for row in fake_bot.edits[-1]["keyboard"]["buttons"]
        for button in row
    ]
    assert "hw:edit_subject" in commands


@pytest.mark.anyio
async def test_vk_edit_clarification_round(
    fake_bot, hw_edit_backend, monkeypatch
):
    calls, state = hw_edit_backend

    async def draft_homework_edit(
        user_id, homework_id, raw_text, clarifications=None, *, platform="telegram"
    ):
        calls["draft_edit"].append(
            (user_id, homework_id, raw_text, list(clarifications or []))
        )
        if not clarifications:
            return {
                "homework_id": homework_id,
                "fields": [],
                "has_changes": False,
                "needs_clarification": True,
                "clarification_question": "На какую дату?",
            }
        return dict(HW_EDIT_DRAFT)

    monkeypatch.setattr(api_client, "draft_homework_edit", draft_homework_edit)

    await dispatch_callback(
        fake_bot, callback("homework.edit.start", payload={"id": 7})
    )
    await dispatch_message(fake_bot, message("перенеси срок"))

    clarification = fake_bot.sent[-1]
    assert "На какую дату?" in clarification["text"]
    assert fake_bot.fsm.get_state(100) == "hw_edit_clarify"

    await dispatch_message(fake_bot, message("на пятницу"))
    assert "Предпросмотр изменений" in fake_bot.sent[-1]["text"]
    assert calls["draft_edit"][-1] == (100, 7, "перенеси срок", ["на пятницу"])


class RecordingApi:
    """VK API, который запоминает отправленные и отредактированные тексты."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.edits: list[str] = []

    async def send_message(self, peer_id, text, **kwargs):
        self.sent.append(text)
        return {"conversation_message_id": 1}

    async def edit_message(self, peer_id, *, text, **kwargs):
        self.edits.append(text)
        return {}


@pytest.mark.anyio
async def test_vk_bot_strips_telegram_markup_on_send_and_edit():
    api = RecordingApi()
    bot = VkBot(api=api, fsm=Fsm(), profiles=FakeProfiles())

    await bot.send(100, "📅 <b>Эта неделя</b> &amp; 5 < 6 > 3")
    await bot.edit(callback("noop"), "A &lt;b&gt;B&lt;/b&gt; <i>C</i>")

    assert api.sent == ["📅 Эта неделя & 5 < 6 > 3"]
    assert api.edits == ["A B C"]
