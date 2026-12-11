from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings
from app.db_config import ResolvedDatabase, engine_kwargs, select_database


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


settings = get_settings()

# Online database if credentials are configured, otherwise the local DATABASE_URL (with an
# optional SQLite fallback in development). The reachability check runs once, here.
database_info: ResolvedDatabase = select_database(settings)
database_mode: str = database_info.mode
database_backend: str = database_info.backend
database_display_url: str = database_info.display_url  # password masked

engine = create_engine(database_info.url, **engine_kwargs(database_info, settings))

if database_info.is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
