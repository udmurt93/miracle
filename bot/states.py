"""FSM-состояния бота.

Пока одно состояние: онбординг ждёт инвайт-код текстом после нажатия
кнопки «Присоединиться по коду».
"""

from aiogram.fsm.state import State, StatesGroup


class OnboardingStates(StatesGroup):
    waiting_for_code = State()
