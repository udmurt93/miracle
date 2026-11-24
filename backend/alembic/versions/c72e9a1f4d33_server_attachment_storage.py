"""server-side attachment storage

Вложения перестают быть только ссылкой на Telegram: файл может быть
загружен через Mini App/HTTP и лежать на диске. Поэтому
attachments.telegram_file_id становится nullable, а рядом появляются
storage_path (путь относительно ATTACHMENTS_DIR), mime_type и file_size.

Данные не переносятся: существующие строки остаются с непустым
telegram_file_id, новые колонки nullable.

Revision ID: c72e9a1f4d33
Revises: b41d7c9a05e3
Create Date: 2026-11-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c72e9a1f4d33'
down_revision: Union[str, Sequence[str], None] = 'b41d7c9a05e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        'attachments',
        'telegram_file_id',
        existing_type=sa.String(),
        nullable=True,
    )
    op.add_column(
        'attachments',
        sa.Column('storage_path', sa.String(length=500), nullable=True),
    )
    op.add_column(
        'attachments',
        sa.Column('mime_type', sa.String(length=100), nullable=True),
    )
    op.add_column(
        'attachments',
        sa.Column('file_size', sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # В старой схеме вложение без telegram_file_id невозможно: такие строки
    # (загруженные из Mini App) приходится удалить, иначе NOT NULL упадёт.
    op.execute(
        sa.text('DELETE FROM attachments WHERE telegram_file_id IS NULL')
    )
    op.alter_column(
        'attachments',
        'telegram_file_id',
        existing_type=sa.String(),
        nullable=False,
    )
    op.drop_column('attachments', 'file_size')
    op.drop_column('attachments', 'mime_type')
    op.drop_column('attachments', 'storage_path')
