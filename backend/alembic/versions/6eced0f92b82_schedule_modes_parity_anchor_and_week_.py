"""schedule modes, parity anchor and week types

Режим расписания группы ("weekly"/"biweekly"), якорь чётности и тип недели
слота ("every"/"odd"/"even"). Данные не переносим: новые колонки получают
server_default ("weekly"/"every"), то есть существующие группы и слоты
продолжают работать как еженедельное расписание.

Revision ID: 6eced0f92b82
Revises: fb9e1642b2b9
Create Date: 2026-11-15 23:13:38.164770

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6eced0f92b82'
down_revision: Union[str, Sequence[str], None] = 'fb9e1642b2b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'groups',
        sa.Column(
            'schedule_mode', sa.String(length=20),
            server_default='weekly', nullable=False,
        ),
    )
    op.add_column('groups', sa.Column('parity_anchor', sa.Date(), nullable=True))

    op.add_column(
        'schedule_entries',
        sa.Column(
            'week_type', sa.String(length=10),
            server_default='every', nullable=False,
        ),
    )
    # Один и тот же предмет в один день недели теперь может стоять и в
    # нечётную, и в чётную неделю — уникальность расширяется типом недели.
    op.drop_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id',
        'schedule_entries',
        type_='unique',
    )
    op.create_unique_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id_week_type',
        'schedule_entries',
        ['group_id', 'weekday', 'subject_id', 'week_type'],
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Откат теряет недельную специализацию слотов: odd/even становятся
    # неотличимы от every. Перед возвратом старого констрейнта схлопываем
    # дубли (один предмет в один день на разных неделях), иначе он не
    # создастся. Оставляем самый ранний слот — тот, что был добавлен первым.
    op.execute(
        sa.text(
            "DELETE FROM schedule_entries WHERE id NOT IN ("
            "SELECT MIN(id) FROM schedule_entries "
            "GROUP BY group_id, weekday, subject_id)"
        )
    )
    op.drop_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id_week_type',
        'schedule_entries',
        type_='unique',
    )
    op.create_unique_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id',
        'schedule_entries',
        ['group_id', 'weekday', 'subject_id'],
    )
    op.drop_column('schedule_entries', 'week_type')

    op.drop_column('groups', 'parity_anchor')
    op.drop_column('groups', 'schedule_mode')
