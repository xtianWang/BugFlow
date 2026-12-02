from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session

from app.config import DATABASE_URL


def configure_sqlite(target_engine):
    @event.listens_for(target_engine, "connect")
    def configure(connection, _):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 5000")
            url = target_engine.url
            if url.database not in (None, "", ":memory:", "file::memory:") and url.query.get("mode") != "memory":
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA synchronous = NORMAL")
        finally:
            cursor.close()


def build_engine(url):
    target_engine = create_engine(url)
    if target_engine.dialect.name == "sqlite":
        configure_sqlite(target_engine)
    return target_engine


engine = build_engine(DATABASE_URL)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
