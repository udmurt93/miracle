"""personal homework scope

Шаг 23.1: личные домашние задания.

1. У `homework_items` появляется `personal_user_id`:
   - NULL — обычное ГРУППОВОЕ задание (видно всей группе);
   - user_id — ЛИЧНОЕ задание только этого участника. Оно не попадает в
     списки, поиск, дедупликацию и эндпоинты других участников (включая
     владельца группы), а создавать его может любой участник без права
     публикации в группе.
2. Внешний ключ с ON DELETE CASCADE: удаление пользователя уносит его личные
   задания. Индекс по колонке нужен фильтрам видимости и удалению при выходе
   из группы.

Каскад вложений и отметок выполнения обеспечивается на уровне ORM
(`cascade="all, delete-orphan"` в моделях): в SQLite тестов внешние ключи не
включены, поэтому полагаться только на БД нельзя, а существующие FK-ограничения
не пересоздаются.

Revision ID: a1c4e7d92b30
Revises: 9f1a2b3c4d5e
Create Date: 2026-12-04 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1c4e7d92b30'
down_revision: Union[str, Sequence[str], None] = '9f1a2b3c4d5e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERSONAL_FK_NAME = 'fk_homework_items_personal_user_id_users'
PERSONAL_INDEX_NAME = 'ix_homework_items_personal_user_id'


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'homework_items',
        sa.Column('personal_user_id', sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        PERSONAL_FK_NAME,
        'homework_items',
        'users',
        ['personal_user_id'],
        ['id'],
        ondelete='CASCADE',
    )
    op.create_index(
        PERSONAL_INDEX_NAME,
        'homework_items',
        ['personal_user_id'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(PERSONAL_INDEX_NAME, table_name='homework_items')
    op.drop_constraint(
        PERSONAL_FK_NAME, 'homework_items', type_='foreignkey'
    )
    op.drop_column('homework_items', 'personal_user_id')
