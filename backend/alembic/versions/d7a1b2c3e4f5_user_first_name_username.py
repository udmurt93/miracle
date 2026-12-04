"""user first_name and username for members list

Шаг 25.1: имена и @username участников.

`users.first_name` и `users.username` — необязательные данные из Telegram.
Нужны, чтобы `/groups/members` и `/groups/me` показывали людей по имени,
а не только по `full_name`/telegram_user_id. `username` хранится БЕЗ
ведущего "@" и обрезается до 100 символов, `first_name` — до 150.

Revision ID: d7a1b2c3e4f5
Revises: c5f2a8e13d47
Create Date: 2026-12-06 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7a1b2c3e4f5'
down_revision: Union[str, Sequence[str], None] = 'c5f2a8e13d47'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'users', sa.Column('first_name', sa.String(length=150), nullable=True)
    )
    op.add_column(
        'users', sa.Column('username', sa.String(length=100), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'username')
    op.drop_column('users', 'first_name')
