"""Тесты онбординг-хендлеров бота (bot/handlers/start.py).

Сеть не используется: HTTP-клиент бэкенда (`bot.api_client`) и Telegram-сессия
aiogram подменяются заглушками из `tests/unit/conftest.py`. Хендлеры
прогоняются через настоящий `Dispatcher`, поэтому фильтры, FSM и регистрация
роутера проверяются как в продакшене.
"""

from __future__ import annotations

import pytest
from aiogram.fsm.storage.base import StorageKey

from aiogram.types import ReplyKeyboardMarkup

from bot import api_client
from bot.api_client import ApiError
from bot.config import settings as bot_settings
from bot.formatting import TEXT_EXPECTED_HINT
from bot.keyboards import MAIN_MENU_BUTTONS
from bot.states import HomeworkStates, OnboardingStates
from tests.unit.conftest import feed_callback, feed_message, photo_sizes


STATUS = {
    "invite_code": "ABC1234",
    "posting_policy": "owner_only",
    "is_owner": True,
    "can_post": True,
}


def _patch(monkeypatch: pytest.MonkeyPatch, **funcs) -> None:
    for name, func in funcs.items():
        monkeypatch.setattr(api_client, name, func)


@pytest.mark.anyio
async def test_start_without_group_shows_onboarding_keyboard(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1001)

    assert len(session_fake.sent) == 1
    markup = session_fake.sent[0]["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert callbacks == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_start_with_deeplink_joins_and_shows_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    joined_with: list[tuple] = []

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined_with.append((user_id, invite_code))
        return {**STATUS, "is_owner": False, "can_post": False}

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start abc1234", 1002)

    assert joined_with == [(1002, "ABC1234")]
    assert "ABC1234" in session_fake.sent[-1]["text"]
    assert "miracle_bot?start=join_ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_start_with_deeplink_unknown_code_shows_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(*args, **kwargs) -> dict:
        raise ApiError(404, "Invite code 'ZZZ' not found")

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start ZZZ", 1003)

    last = session_fake.sent[-1]
    assert "не найден" in last["text"]
    assert last["reply_markup"] is not None


@pytest.mark.anyio
async def test_start_with_deeplink_when_already_in_group_ignores_code(
    dp, bot, session_fake, monkeypatch
) -> None:
    """Deep-link не должен дёргать join, если юзер уже в группе."""
    join_calls: list = []

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_join(*args, **kwargs) -> dict:
        join_calls.append(args)
        return STATUS

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start ABC1234", 1004)

    assert join_calls == []
    assert "уже состоите в группе" in session_fake.sent[-2]["text"]
    assert "ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_start_with_join_prefix_deeplink_joins(
    dp, bot, session_fake, monkeypatch
) -> None:
    joined_with: list[tuple] = []

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined_with.append((user_id, invite_code))
        return {**STATUS, "is_owner": False, "can_post": False}

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start join_abc1234", 1012)

    assert joined_with == [(1012, "ABC1234")]
    assert "join_ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_start_with_join_prefix_unknown_code_shows_error(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    async def fake_join(*args, **kwargs) -> dict:
        raise ApiError(404, "not found")

    _patch(
        monkeypatch,
        register_user=fake_register,
        get_my_group=fake_get,
        join_group=fake_join,
    )

    await feed_message(dp, bot, "/start join_ZZZ", 1013)

    last = session_fake.sent[-1]
    assert "не найден" in last["text"]
    assert last["reply_markup"] is not None


@pytest.mark.anyio
async def test_callback_create_group_success_shows_owner_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_create(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, create_group=fake_create)

    await feed_callback(dp, bot, "onboarding:create:confirm", 1011)

    last = session_fake.edits[-1]["text"]
    assert "ABC1234" in last
    assert "владелец" in last
    assert len(session_fake.answered) == 1
    markup = session_fake.edits[-1]["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert callbacks == ["grp:qr"]


@pytest.mark.anyio
async def test_callback_create_group_409_shows_current_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_create(*args, **kwargs) -> dict:
        raise ApiError(409, "Вы уже состоите в группе ABC1234")

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, create_group=fake_create, get_my_group=fake_get)

    await feed_callback(dp, bot, "onboarding:create:confirm", 1005)

    last = session_fake.edits[-1]["text"]
    assert "уже состоите в группе" in last
    assert "ABC1234" in last


@pytest.mark.anyio
async def test_waiting_for_code_joins_with_uppercased_code(
    dp, bot, session_fake, monkeypatch
) -> None:
    joined_with: list[tuple] = []

    async def fake_join(user_id, full_name, invite_code) -> dict:
        joined_with.append((user_id, invite_code))
        return STATUS

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, join_group=fake_join, get_my_group=fake_get)

    # Сначала кнопка «Войти по коду» переводит в состояние.
    await feed_callback(dp, bot, "onboarding:join", 1006)
    # Затем пользователь присылает код строчными буквами.
    await feed_message(dp, bot, "  abc1234 ", 1006)

    assert joined_with == [(1006, "ABC1234")]
    assert "ABC1234" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_waiting_for_code_unknown_keeps_state(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_join(*args, **kwargs) -> dict:
        raise ApiError(404, "not found")

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, join_group=fake_join, get_my_group=fake_get)

    await feed_callback(dp, bot, "onboarding:join", 1007)
    await feed_message(dp, bot, "WRONG", 1007)

    assert "Код приглашения не найден" in session_fake.sent[-1]["text"]
    # Состояние сохранилось: повторный ввод снова обрабатывается как код.
    key = StorageKey(bot_id=bot.id, chat_id=1007, user_id=1007)
    assert await dp.fsm.storage.get_state(key) == "OnboardingStates:waiting_for_code"


@pytest.mark.anyio
async def test_leave_without_group(dp, bot, session_fake, monkeypatch) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_message(dp, bot, "/leave", 1008)

    assert "не в группе" in session_fake.sent[-1]["text"]


@pytest.mark.anyio
async def test_leave_confirm_calls_backend(dp, bot, session_fake, monkeypatch) -> None:
    left_ids: list[int] = []

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_leave(user_id: int) -> bool:
        left_ids.append(user_id)
        return True

    _patch(monkeypatch, get_my_group=fake_get, leave_group=fake_leave)

    await feed_message(dp, bot, "/leave", 1009)
    assert session_fake.sent[-1]["reply_markup"] is not None

    await feed_callback(dp, bot, "leave:confirm", 1009)

    assert left_ids == [1009]
    assert "У вас ещё нет группы" in session_fake.edits[-1]["text"]
    callbacks = [
        b.callback_data
        for row in session_fake.edits[-1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert callbacks == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_leave_cancel_does_not_call_backend(
    dp, bot, session_fake, monkeypatch
) -> None:
    leave_calls: list = []

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_leave(user_id: int) -> bool:
        leave_calls.append(user_id)
        return True

    async def fake_members(user_id: int) -> list[dict]:
        return [
            {
                "telegram_user_id": 1010,
                "full_name": "Иван",
                "is_owner": True,
                "can_post": True,
            }
        ]

    _patch(
        monkeypatch,
        get_my_group=fake_get,
        leave_group=fake_leave,
        list_members=fake_members,
    )

    await feed_message(dp, bot, "/leave", 1010)
    await feed_callback(dp, bot, "leave:cancel", 1010)

    assert leave_calls == []
    assert "Настройки группы" in session_fake.edits[-1]["text"]
    callbacks = [
        b.callback_data
        for row in session_fake.edits[-1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "grp:leave" in callbacks


# --- нижнее меню (Шаг 19) ---


def _menu_texts(markup: ReplyKeyboardMarkup) -> set[str]:
    return {button.text for row in markup.keyboard for button in row}


@pytest.mark.anyio
async def test_start_with_group_shows_main_menu_keyboard(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1020)

    markup = session_fake.sent[-1]["reply_markup"]
    assert isinstance(markup, ReplyKeyboardMarkup)
    assert _menu_texts(markup) == set(MAIN_MENU_BUTTONS)
    assert markup.is_persistent is True
    assert markup.resize_keyboard is True


@pytest.mark.anyio
async def test_create_group_sends_main_menu_after_inline_status(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_create(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, create_group=fake_create)

    await feed_callback(dp, bot, "onboarding:create:confirm", 1021)

    # Статус с QR остаётся в изменённом сообщении, меню — новым сообщением.
    assert _menu_texts(session_fake.sent[-1]["reply_markup"]) == set(
        MAIN_MENU_BUTTONS
    )


@pytest.mark.anyio
async def test_join_by_code_sends_main_menu(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_join(*args, **kwargs) -> dict:
        return STATUS

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, join_group=fake_join, get_my_group=fake_get)

    await feed_callback(dp, bot, "onboarding:join", 1022)
    await feed_message(dp, bot, "ABC1234", 1022)

    assert _menu_texts(session_fake.sent[-1]["reply_markup"]) == set(
        MAIN_MENU_BUTTONS
    )


@pytest.mark.anyio
async def test_leave_confirm_returns_to_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    async def fake_leave(user_id: int) -> bool:
        return True

    _patch(monkeypatch, get_my_group=fake_get, leave_group=fake_leave)

    await feed_message(dp, bot, "/leave", 1023)
    await feed_callback(dp, bot, "leave:confirm", 1023)

    assert "У вас ещё нет группы" in session_fake.edits[-1]["text"]
    assert session_fake.edits[-1]["reply_markup"] is not None


# --- кнопка Mini App (Шаг 20.1) ---


def _webapp_buttons(messages: list[dict]) -> list:
    """Все inline-кнопки WebApp по отправленным сообщениям."""
    buttons = []
    for message in messages:
        markup = message.get("reply_markup")
        inline = getattr(markup, "inline_keyboard", None)
        if not inline:
            continue
        for row in inline:
            for button in row:
                if getattr(button, "web_app", None) is not None:
                    buttons.append(button)
    return buttons


@pytest.mark.anyio
async def test_start_with_webapp_url_adds_webapp_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    monkeypatch.setattr(bot_settings, "webapp_url", "https://example.com/app")

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1030)

    buttons = _webapp_buttons(session_fake.sent)
    assert len(buttons) == 1
    assert buttons[0].text == "📱 Открыть приложение"
    assert buttons[0].web_app.url == "https://example.com/app"


@pytest.mark.anyio
async def test_start_without_webapp_url_has_no_webapp_button(
    dp, bot, session_fake, monkeypatch
) -> None:
    monkeypatch.setattr(bot_settings, "webapp_url", "")

    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1031)

    assert _webapp_buttons(session_fake.sent) == []


# --- Шаг 25.2: /start поверх FSM и медиа в ожидании кода ---


@pytest.mark.anyio
async def test_start_with_active_state_warns_about_cancellation(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    context = dp.fsm.get_context(bot=bot, chat_id=1040, user_id=1040)
    await context.set_state(HomeworkStates.waiting_for_clarification)

    await feed_message(dp, bot, "/start", 1040)

    assert session_fake.sent[0]["text"].startswith(
        "ℹ️ Незавершённое действие отменено.\n\n"
    )
    assert await context.get_state() is None


@pytest.mark.anyio
async def test_start_without_state_has_no_cancellation_prefix(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs) -> dict:
        return STATUS

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1041)

    assert "Незавершённое действие отменено" not in session_fake.sent[0]["text"]


@pytest.mark.anyio
async def test_photo_in_invite_code_state_asks_for_text_and_keeps_state(
    dp, bot, session_fake
) -> None:
    context = dp.fsm.get_context(bot=bot, chat_id=1042, user_id=1042)
    await context.set_state(OnboardingStates.waiting_for_code)

    await feed_message(
        dp, bot, None, 1042, update_id=3, photo=photo_sizes()
    )

    assert session_fake.sent[-1]["text"] == TEXT_EXPECTED_HINT
    assert await context.get_state() == OnboardingStates.waiting_for_code.state


# --- Шаг 29.8: подтверждение создания и отмена входа по коду ---


@pytest.mark.anyio
async def test_create_starts_with_confirmation_and_cancel_returns_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, get_my_group=fake_get)

    await feed_callback(dp, bot, "onboarding:create", 1050)

    assert "Создать группу? Вы станете её владельцем." in session_fake.edits[-1]["text"]
    callbacks = [
        b.callback_data
        for row in session_fake.edits[-1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert callbacks == ["onboarding:create:confirm", "onboarding:create:cancel"]

    await feed_callback(dp, bot, "onboarding:create:cancel", 1050)

    assert "У вас ещё нет группы" in session_fake.edits[-1]["text"]
    callbacks = [
        b.callback_data
        for row in session_fake.edits[-1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert callbacks == ["onboarding:create", "onboarding:join"]


@pytest.mark.anyio
async def test_start_is_idempotent_without_group(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_register(*args, **kwargs) -> dict:
        return {}

    async def fake_get(*args, **kwargs):
        return None

    _patch(monkeypatch, register_user=fake_register, get_my_group=fake_get)

    await feed_message(dp, bot, "/start", 1051)
    await feed_message(dp, bot, "/start", 1051)

    for record in session_fake.sent[-2:]:
        texts = [
            b.text
            for row in record["reply_markup"].inline_keyboard
            for b in row
        ]
        assert texts == ["Создать группу", "Войти по коду"]


@pytest.mark.anyio
async def test_section_button_without_group_shows_onboarding(
    dp, bot, session_fake, monkeypatch
) -> None:
    async def fake_list(*args, **kwargs):
        raise ApiError(400, "no group")

    _patch(monkeypatch, list_homework=fake_list)

    await feed_message(dp, bot, "📋 Задания", 1052)

    assert "Вы не в группе" in session_fake.sent[-1]["text"]
    callbacks = [
        b.callback_data
        for row in session_fake.sent[-1]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert callbacks == ["onboarding:create", "onboarding:join"]
