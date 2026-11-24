"""FSM-состояния бота.

`OnboardingStates` — онбординг ждёт инвайт-код текстом после нажатия кнопки
«Присоединиться по коду».
`HomeworkStates` — диалог подтверждения ДЗ: `confirming` (показан предпросмотр
с кнопками) и `waiting_for_clarification` (ждём уточнение текстом).
`ScheduleStates` — добавление предмета в расписание: `waiting_for_weekday`
(показан выбор дня), `waiting_for_week_type` (день выбран, ждём тип недели в
режиме «две недели»), `waiting_for_parity` (ждём выбор чётности текущей недели)
и `waiting_for_subject` (день и тип выбраны, ждём название предмета текстом).
`waiting_for_import` — ждём фото/таблицу/текст для массового импорта;
`confirming_import` — предпросмотр распознанного расписания показан, ждём
«Дополнить / Заменить целиком».
`SearchStates` — `/search` без аргументов: ждём слово или фразу для поиска.
"""

from aiogram.fsm.state import State, StatesGroup


class OnboardingStates(StatesGroup):
    waiting_for_code = State()


class HomeworkStates(StatesGroup):
    confirming = State()
    waiting_for_clarification = State()


class ScheduleStates(StatesGroup):
    waiting_for_weekday = State()
    waiting_for_week_type = State()
    waiting_for_parity = State()
    waiting_for_subject = State()
    waiting_for_import = State()
    confirming_import = State()


class SearchStates(StatesGroup):
    waiting_for_query = State()
