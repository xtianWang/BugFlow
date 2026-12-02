from unittest.mock import patch

import pytest
from sqlalchemy.engine import make_url

from app.database import build_engine


@pytest.mark.parametrize("url", ["sqlite://", "sqlite+pysqlite:///:memory:", "file"])
def test_sqlite_connection_options(url, tmp_path):
    if url == "file":
        url = f"sqlite:///{tmp_path / 'lab.db'}"
    engine = build_engine(url)
    try:
        with engine.connect() as connection:
            pragma = connection.exec_driver_sql
            assert pragma("PRAGMA foreign_keys").scalar_one() == 1
            assert pragma("PRAGMA busy_timeout").scalar_one() == 5000
            expected = "memory" if engine.url.database in (None, ":memory:") else "wal"
            assert pragma("PRAGMA journal_mode").scalar_one() == expected
    finally:
        engine.dispose()


PG_URL = "postgresql+psycopg://lab@localhost/bugflow"


def test_postgres_skips_sqlite_configuration():
    with patch("app.database.create_engine") as create, patch("app.database.configure_sqlite") as configure:
        create.return_value.dialect.name = make_url(PG_URL).get_backend_name()
        assert build_engine(PG_URL) is create.return_value
        create.assert_called_once_with(PG_URL)
        configure.assert_not_called()


def test_postgres_driver_initializes_offline():
    pytest.importorskip("psycopg")
    engine = build_engine(PG_URL)
    try:
        assert engine.url == make_url(PG_URL)
        assert engine.dialect.name == "postgresql"
        _, params = engine.dialect.create_connect_args(engine.url)
        assert "check_same_thread" not in params
    finally:
        engine.dispose()
