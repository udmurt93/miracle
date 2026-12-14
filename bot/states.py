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
`HomeworkEditStates` — редактирование уже сохранённого задания (Шаг 23.2):
ждём новый предмет, описание, дату или файл. В каждом состоянии в FSM лежит
`edit_homework_id`, чтобы шаг не зависел от того, что успело сохраниться.
`NotificationStates` — настройки уведомлений (Шаг 24.2a): `waiting_for_time`
ждёт время отправки текстом (`HH:MM`), `waiting_for_lead_days` — число дней
до сдачи (0..30). Ошибка формата состояние НЕ сбрасывает.
"""

from aiogram.fsm.state import State, StatesGroup


class OnboardingStates(StatesGroup):
    waiting_for_code = State()


class HomeworkStates(StatesGroup):
    confirming = State()
    waiting_for_clarification = State()
    manual_subject = State()
    manual_description = State()
    manual_deadline = State()


class ScheduleStates(StatesGroup):
    waiting_for_weekday = State()
    waiting_for_week_type = State()
    waiting_for_parity = State()
    waiting_for_subject = State()
    waiting_for_import = State()
    confirming_import = State()


class SearchStates(StatesGroup):
    waiting_for_query = State()


class HomeworkEditStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_clarification = State()
    preview = State()
    manual = State()
    waiting_for_subject = State()
    waiting_for_description = State()
    waiting_for_deadline = State()
    waiting_for_attachment = State()


class NotificationStates(StatesGroup):
    waiting_for_time = State()
    waiting_for_lead_days = State()
