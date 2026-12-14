"""notification lead days instead of horizon list

Шаг 24.2: ежедневные напоминания в окне N дней.

Раньше `days_before` хранил CSV горизонтов {0,1,2,3,7}, и сводка приходила
только ровно за выбранные дни. Теперь пользователь задаёт одно число
`lead_days` (0..30): каждый день в окне [0..N] до сдачи приходит ежедневная
сводка со всеми актуальными заданиями.

Перенос данных: из старого CSV берётся максимальный горизонт (например,
"0,1,3" → 3), пустое или битое значение → 1. Так пользователь продолжает
получать напоминания не реже, чем раньше.

Revision ID: 4d7c1a9e2b60
Revises: e8b2c4d6a901
Create Date: 2026-12-14 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
# ВАЖНО: миграция работает с notification_settings, которая создаётся в
# c5f2a8e13d47, поэтому она продолжает актуальную ветку e8b2c4d6a901, а не
# общий предок 9f1a2b3c4d5e (иначе Alembic получил бы два head).
revision: str = '4d7c1a9e2b60'
down_revision: Union[str, Sequence[str], None] = 'e8b2c4d6a901'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _legacy_days(value: str | None) -> list[int]:
    """Допустимые горизонты из старого CSV."""
    days: list[int] = []
    if not value:
        return days
    for chunk in value.split(','):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            number = int(chunk)
        except ValueError:
            continue
        if 0 <= number <= 30:
            days.append(number)
    return days


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'notification_settings',
        sa.Column(
            'lead_days',
            sa.Integer(),
            nullable=False,
            server_default='1',
        ),
    )

    table = sa.table(
        'notification_settings',
        sa.column('user_id', sa.Integer()),
        sa.column('days_before', sa.String(length=50)),
        sa.column('lead_days', sa.Integer()),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(table.c.user_id, table.c.days_before)
    ).all()
    for user_id, legacy in rows:
        days = _legacy_days(legacy)
        bind.execute(
            table.update()
            .where(table.c.user_id == user_id)
            .values(lead_days=max(days) if days else 1)
        )

    op.drop_column('notification_settings', 'days_before')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column(
        'notification_settings',
        sa.Column(
            'days_before',
            sa.String(length=50),
            nullable=False,
            server_default='1',
        ),
    )

    table = sa.table(
        'notification_settings',
        sa.column('user_id', sa.Integer()),
        sa.column('days_before', sa.String(length=50)),
        sa.column('lead_days', sa.Integer()),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(table.c.user_id, table.c.lead_days)
    ).all()
    for user_id, lead_days in rows:
        bind.execute(
            table.update()
            .where(table.c.user_id == user_id)
            .values(days_before=str(lead_days))
        )

    op.drop_column('notification_settings', 'lead_days')
