"""schedule lesson details and multiple slots per day

Шаг 22.1: полноценное университетское расписание.

1. У слота появляются необязательные lesson_number (1..20), lesson_time,
   room и teacher. Данные не переносятся: новые колонки nullable, старые
   строки остаются «слотом без деталей».
2. Удаляются два частичных уникальных индекса
   (uq_schedule_entries_group_slot / uq_schedule_entries_personal_slot):
   один и тот же предмет может стоять в один день дважды — лекция и
   практика, две пары подряд, разные подгруппы. Уникальность по
   (weekday, subject_id, week_type) запрещала такое расписание.

Downgrade возвращает индексы, а перед этим схлопывает появившиеся дубли
(оставляет строку с минимальным id): иначе создание UNIQUE упадёт на
данных, которые новая схема разрешает.

Revision ID: 9f1a2b3c4d5e
Revises: c72e9a1f4d33
Create Date: 2026-11-27 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9f1a2b3c4d5e'
down_revision: Union[str, Sequence[str], None] = 'c72e9a1f4d33'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'schedule_entries',
        sa.Column('lesson_number', sa.Integer(), nullable=True),
    )
    op.add_column(
        'schedule_entries',
        sa.Column('lesson_time', sa.String(length=50), nullable=True),
    )
    op.add_column(
        'schedule_entries',
        sa.Column('room', sa.String(length=100), nullable=True),
    )
    op.add_column(
        'schedule_entries',
        sa.Column('teacher', sa.String(length=150), nullable=True),
    )

    # Две пары одного предмета в один день — норма, а не дубль.
    op.drop_index(
        'uq_schedule_entries_group_slot', table_name='schedule_entries'
    )
    op.drop_index(
        'uq_schedule_entries_personal_slot', table_name='schedule_entries'
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Старая схема запрещает дубли по (group_id, [user_id,] weekday,
    # subject_id, week_type), поэтому сначала оставляем по одной строке на
    # такую комбинацию — с минимальным id. COALESCE нужен, чтобы общие слоты
    # (user_id IS NULL) группировались вместе: NULL != NULL в GROUP BY не
    # мешает, но условие ниже сравнивает область явно.
    op.execute(
        sa.text(
            """
            DELETE FROM schedule_entries
            WHERE id NOT IN (
                SELECT MIN(id) FROM schedule_entries
                GROUP BY
                    group_id,
                    COALESCE(user_id, 0),
                    weekday,
                    subject_id,
                    week_type
            )
            """
        )
    )

    op.create_index(
        'uq_schedule_entries_group_slot',
        'schedule_entries',
        ['group_id', 'weekday', 'subject_id', 'week_type'],
        unique=True,
        postgresql_where=sa.text('user_id IS NULL'),
    )
    op.create_index(
        'uq_schedule_entries_personal_slot',
        'schedule_entries',
        ['group_id', 'user_id', 'weekday', 'subject_id', 'week_type'],
        unique=True,
        postgresql_where=sa.text('user_id IS NOT NULL'),
    )

    op.drop_column('schedule_entries', 'teacher')
    op.drop_column('schedule_entries', 'room')
    op.drop_column('schedule_entries', 'lesson_time')
    op.drop_column('schedule_entries', 'lesson_number')
