import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.routes import application


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "issues.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE issues(id INTEGER PRIMARY KEY, status TEXT);
            INSERT INTO issues VALUES (1, 'open');
        """)
    with TestClient(application(path)) as client, closing(sqlite3.connect(path)) as observer:
        yield client, observer
