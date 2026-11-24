"""personal schedules and schedule-based deadlines

Личные расписания участников (schedule_entries.user_id) и признак
«срок считается по расписанию» у домашнего задания
(homework_items.deadline_from_schedule).

Уникальность слотов переезжает с одного UniqueConstraint на два ЧАСТИЧНЫХ
уникальных индекса: в PostgreSQL два NULL не равны друг другу, поэтому
UNIQUE(group_id, user_id, weekday, subject_id, week_type) не мешал бы
вставлять сколько угодно общих слотов (user_id IS NULL). Частичные индексы
проверяют только свою область — общую и личную по отдельности.

Данные не переносятся: новые колонки nullable/server_default, а удаляемый
констрейнт к этому моменту (миграция 6eced0f92b82) допускает не больше одной
строки на (group_id, weekday, subject_id, week_type), то есть после переноса
на частичный индекс дублей быть не может.

Revision ID: b41d7c9a05e3
Revises: 6eced0f92b82
Create Date: 2026-11-24 10:12:05.318742

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b41d7c9a05e3'
down_revision: Union[str, Sequence[str], None] = '6eced0f92b82'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'schedule_entries',
        sa.Column('user_id', sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        'fk_schedule_entries_user_id_users',
        'schedule_entries',
        'users',
        ['user_id'],
        ['id'],
    )

    op.drop_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id_week_type',
        'schedule_entries',
        type_='unique',
    )
    # Общая область: слоты группы (user_id IS NULL).
    op.create_index(
        'uq_schedule_entries_group_slot',
        'schedule_entries',
        ['group_id', 'weekday', 'subject_id', 'week_type'],
        unique=True,
        postgresql_where=sa.text('user_id IS NULL'),
    )
    # Личная область: слоты конкретного участника.
    op.create_index(
        'uq_schedule_entries_personal_slot',
        'schedule_entries',
        ['group_id', 'user_id', 'weekday', 'subject_id', 'week_type'],
        unique=True,
        postgresql_where=sa.text('user_id IS NOT NULL'),
    )

    op.add_column(
        'homework_items',
        sa.Column(
            'deadline_from_schedule', sa.Boolean(),
            server_default='false', nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('homework_items', 'deadline_from_schedule')

    # В старой схеме личных расписаний нет вообще, поэтому личные слоты
    # приходится удалить: иначе (group_id, weekday, subject_id, week_type)
    # мог бы оказаться неуникальным и возврат констрейнта упал бы.
    op.execute(sa.text('DELETE FROM schedule_entries WHERE user_id IS NOT NULL'))

    op.drop_index(
        'uq_schedule_entries_personal_slot', table_name='schedule_entries'
    )
    op.drop_index(
        'uq_schedule_entries_group_slot', table_name='schedule_entries'
    )
    op.create_unique_constraint(
        'uq_schedule_entries_group_id_weekday_subject_id_week_type',
        'schedule_entries',
        ['group_id', 'weekday', 'subject_id', 'week_type'],
    )

    op.drop_constraint(
        'fk_schedule_entries_user_id_users',
        'schedule_entries',
        type_='foreignkey',
    )
    op.drop_column('schedule_entries', 'user_id')
