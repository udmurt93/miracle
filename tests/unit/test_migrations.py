"""Целостность Alembic-миграций перед деплоем.

`alembic upgrade head` падает в Railway при нескольких head-ревизиях.
Отдельный тест ловит это до пуша: новая миграция должна продолжаться от
актуальной ветки, а не от общего предка.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_alembic_has_single_head() -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script = ScriptDirectory.from_config(config)

    heads = script.get_heads()

    assert len(heads) == 1, f"multiple alembic heads: {sorted(heads)}"
