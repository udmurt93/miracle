"""VK platform identity for users

Шаг 27.1: бэкенд-поддержка ВКонтакте.

`users.telegram_user_id` становится необязательным: у пользователя VK его
нет. Вместо него добавляется `users.vk_user_id` (BigInteger, unique, index).
CHECK-ограничение гарантирует, что у строки есть хотя бы один платформенный
идентификатор.

Миграция написана через `batch_alter_table`, потому что SQLite не умеет
ALTER COLUMN / ADD CONSTRAINT: в тестах и локально Alembic должен работать
и на SQLite, и на PostgreSQL (Railway).

Revision ID: e8b2c4d6a901
Revises: d7a1b2c3e4f5
Create Date: 2026-12-08 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e8b2c4d6a901"
down_revision: Union[str, Sequence[str], None] = "d7a1b2c3e4f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "telegram_user_id",
            existing_type=sa.BigInteger(),
            nullable=True,
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("vk_user_id", sa.BigInteger(), nullable=True))
        batch_op.create_index(
            "ix_users_vk_user_id", ["vk_user_id"], unique=True
        )
        batch_op.create_check_constraint(
            "ck_users_has_platform_id",
            "telegram_user_id IS NOT NULL OR vk_user_id IS NOT NULL",
        )


def downgrade() -> None:
    """Downgrade schema.

    ВНИМАНИЕ: откат невозможен, если в таблице есть VK-пользователи без
    telegram_user_id — `ALTER COLUMN ... NOT NULL` упадёт. Это осознанно:
    удалять таких пользователей автоматически нельзя.
    """
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("ck_users_has_platform_id", type_="check")
        batch_op.drop_index("ix_users_vk_user_id")
        batch_op.drop_column("vk_user_id")
        batch_op.alter_column(
            "telegram_user_id",
            existing_type=sa.BigInteger(),
            nullable=False,
            existing_nullable=True,
        )
