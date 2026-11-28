import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.issues import application


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "issues.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE members(project_id INTEGER, member TEXT);
            INSERT INTO members VALUES (1,'alice'), (2,'bob');
            CREATE TABLE issues(id INTEGER PRIMARY KEY, project_id INTEGER, title TEXT);
            INSERT INTO issues VALUES (1,1,'first'), (2,2,'second');
        """)
    with TestClient(application(path)) as client, closing(sqlite3.connect(path)) as observer:
        yield client, observer
