from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import normalize_database_url, settings

# URL нормализуется: Railway отдаёт `postgres://`, а нужен `postgresql+psycopg://`.
engine = create_engine(
    normalize_database_url(settings.database_url), echo=False, future=True
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db() -> Iterator[Session]:
    """FastAPI-зависимость: сессия на запрос."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
