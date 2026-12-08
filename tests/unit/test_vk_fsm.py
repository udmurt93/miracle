"""Юнит-тесты FSM VK-бота (Шаг 27.3)."""

from __future__ import annotations

from vk_bot.fsm import Fsm


def test_state_and_data_are_isolated_per_user():
    fsm = Fsm()
    fsm.set_state(1, "waiting_for_group_name")
    fsm.set_state(2, "waiting_for_code")

    assert fsm.get_state(1) == "waiting_for_group_name"
    assert fsm.get_state(2) == "waiting_for_code"
    assert fsm.get_state(3) is None


def test_update_data_merges_and_returns_copy():
    fsm = Fsm()
    fsm.update_data(1, name="Группа")
    result = fsm.update_data(1, code="ABC")

    assert result == {"name": "Группа", "code": "ABC"}
    result["code"] = "changed"
    assert fsm.get_data(1) == {"name": "Группа", "code": "ABC"}


def test_clear_removes_state_and_data():
    fsm = Fsm()
    fsm.set_state(1, "waiting_for_code")
    fsm.update_data(1, code="ABC")

    fsm.clear(1)

    assert fsm.get_state(1) is None
    assert fsm.get_data(1) == {}


def test_forget_all_clears_everything():
    fsm = Fsm()
    fsm.set_state(1, "a")
    fsm.set_state(2, "b")

    fsm.forget_all()

    assert fsm.get_state(1) is None
    assert fsm.get_state(2) is None
