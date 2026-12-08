"""Лёгкая in-memory FSM для VK-бота.

У VK нет встроенного хранилища состояний, а для онбординга достаточно
`state` + `data` на пользователя. Хранилище живёт в памяти процесса: после
рестарта незавершённые диалоги сбрасываются (как `MemoryStorage` у aiogram).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FsmEntry:
    """Состояние и данные одного пользователя."""

    state: str | None = None
    data: dict = field(default_factory=dict)


class Fsm:
    """Словарь состояний по `user_id` с удобными операциями."""

    def __init__(self) -> None:
        self._entries: dict[int, FsmEntry] = {}

    def _entry(self, user_id: int) -> FsmEntry:
        return self._entries.setdefault(user_id, FsmEntry())

    def get_state(self, user_id: int) -> str | None:
        entry = self._entries.get(user_id)
        return entry.state if entry is not None else None

    def set_state(self, user_id: int, state: str | None) -> None:
        self._entry(user_id).state = state

    def get_data(self, user_id: int) -> dict:
        entry = self._entries.get(user_id)
        return dict(entry.data) if entry is not None else {}

    def set_data(self, user_id: int, data: dict) -> None:
        self._entry(user_id).data = dict(data)

    def update_data(self, user_id: int, **values) -> dict:
        entry = self._entry(user_id)
        entry.data.update(values)
        return dict(entry.data)

    def clear(self, user_id: int) -> None:
        """Сбросить состояние и данные пользователя (отмена/старт заново)."""
        self._entries.pop(user_id, None)

    def forget_all(self) -> None:
        """Полная очистка — для тестов."""
        self._entries.clear()


__all__ = ["Fsm", "FsmEntry"]
