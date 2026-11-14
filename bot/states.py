"""FSM-состояния бота.

`OnboardingStates` — онбординг ждёт инвайт-код текстом после нажатия кнопки
«Присоединиться по коду».
`HomeworkStates` — диалог подтверждения ДЗ: `confirming` (показан предпросмотр
с кнопками) и `waiting_for_clarification` (ждём уточнение текстом).
`ScheduleStates` — добавление предмета в расписание: день недели уже выбран и
лежит в данных состояния, ждём название предмета текстом.
"""

from aiogram.fsm.state import State, StatesGroup


class OnboardingStates(StatesGroup):
    waiting_for_code = State()


class HomeworkStates(StatesGroup):
    confirming = State()
    waiting_for_clarification = State()


class ScheduleStates(StatesGroup):
    waiting_for_subject = State()
