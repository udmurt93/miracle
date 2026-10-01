"""invite codes, posting policy, schedule entries

Ломающая миграция: группа перестаёт быть Telegram-чатом и становится
виртуальным пространством с инвайт-кодом. Данные не переносим — инвайт-код
и владельца группы нельзя синтезировать из chat_id без бизнес-логики.
На деве применяется на чистую БД (recreate), а не поверх старых строк.

Revision ID: fb9e1642b2b9
Revises: 4832d721fdac
Create Date: 2026-09-30 19:57:55.814141

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fb9e1642b2b9'
down_revision: Union[str, Sequence[str], None] = '4832d721fdac'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'schedule_entries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('group_id', sa.Integer(), nullable=False),
        sa.Column('weekday', sa.Integer(), nullable=False),
        sa.Column('subject_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name='fk_schedule_entries_group_id_groups'),
        sa.ForeignKeyConstraint(['subject_id'], ['subjects.id'], name='fk_schedule_entries_subject_id_subjects'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'group_id', 'weekday', 'subject_id',
            name='uq_schedule_entries_group_id_weekday_subject_id',
        ),
    )

    # groups: chat_id → invite_code + owner + posting_policy
    op.add_column('groups', sa.Column('invite_code', sa.String(), nullable=False))
    op.add_column('groups', sa.Column('owner_user_id', sa.Integer(), nullable=False))
    op.add_column(
        'groups',
        sa.Column('posting_policy', sa.String(), server_default='owner_only', nullable=False),
    )
    op.drop_constraint('groups_telegram_chat_id_key', 'groups', type_='unique')
    op.create_unique_constraint('uq_groups_invite_code', 'groups', ['invite_code'])
    op.create_foreign_key(
        'fk_groups_owner_user_id_users', 'groups', 'users', ['owner_user_id'], ['id']
    )
    op.drop_column('groups', 'telegram_chat_id')

    # users: is_starosta → can_post, группа необязательна
    op.add_column(
        'users',
        sa.Column('can_post', sa.Boolean(), server_default='false', nullable=False),
    )
    op.alter_column('users', 'group_id', existing_type=sa.INTEGER(), nullable=True)
    op.drop_column('users', 'is_starosta')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column(
        'users',
        sa.Column('is_starosta', sa.BOOLEAN(), autoincrement=False, nullable=False),
    )
    op.alter_column('users', 'group_id', existing_type=sa.INTEGER(), nullable=False)
    op.drop_column('users', 'can_post')

    op.add_column(
        'groups',
        sa.Column('telegram_chat_id', sa.BIGINT(), autoincrement=False, nullable=False),
    )
    op.drop_constraint('fk_groups_owner_user_id_users', 'groups', type_='foreignkey')
    op.drop_constraint('uq_groups_invite_code', 'groups', type_='unique')
    op.create_unique_constraint(
        'groups_telegram_chat_id_key', 'groups', ['telegram_chat_id'],
        postgresql_nulls_not_distinct=False,
    )
    op.drop_column('groups', 'posting_policy')
    op.drop_column('groups', 'owner_user_id')
    op.drop_column('groups', 'invite_code')

    op.drop_table('schedule_entries')
