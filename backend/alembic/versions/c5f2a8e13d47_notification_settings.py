"""notification settings for flexible deadline reminders

Шаг 24.1: гибкие уведомления о дедлайнах.

Таблица `notification_settings` — 1-к-1 с `users` (PK = user_id). Строки может
не быть: отсутствие означает настройки по умолчанию (включено, 19:00 по
местному времени, за 1 день, с просроченными, UTC+3). Строка создаётся при
первом изменении настроек или после первой отправки сводки.

`last_notified_date` хранит ЛОКАЛЬНУЮ дату пользователя, за которую сводка уже
доставлена: это защита от повторной отправки при рестарте контейнера в том же
60-минутном окне. Часовой пояс задан смещением в минутах от UTC, без tzdata.

Revision ID: c5f2a8e13d47
Revises: a1c4e7d92b30
Create Date: 2026-12-05 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5f2a8e13d47'
down_revision: Union[str, Sequence[str], None] = 'a1c4e7d92b30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FK_NAME = 'fk_notification_settings_user_id_users'


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'notification_settings',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column(
            'enabled', sa.Boolean(), nullable=False, server_default=sa.text('true')
        ),
        sa.Column(
            'notify_time', sa.String(length=5), nullable=False, server_default='19:00'
        ),
        sa.Column(
            'days_before', sa.String(length=50), nullable=False, server_default='1'
        ),
        sa.Column(
            'include_overdue',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('true'),
        ),
        sa.Column(
            'timezone_offset_minutes',
            sa.Integer(),
            nullable=False,
            server_default='180',
        ),
        sa.Column(
            'timezone_is_manual',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('false'),
        ),
        sa.Column('last_notified_date', sa.Date(), nullable=True),
        sa.Column(
            'updated_at',
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ['user_id'],
            ['users.id'],
            name=FK_NAME,
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('user_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('notification_settings')
