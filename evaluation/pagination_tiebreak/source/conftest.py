import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.api import application


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "issues.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE issues(id INTEGER PRIMARY KEY, priority_rank INTEGER, status TEXT);
            INSERT INTO issues VALUES (1,5,'open'), (2,5,'open'), (3,5,'open'),
                                      (4,2,'open'), (5,8,'closed');
        """)
    with TestClient(application(path)) as client, closing(sqlite3.connect(path)) as observer:
        yield client, observer
