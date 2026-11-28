import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from app.projects import application


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "demo.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE project(id INTEGER PRIMARY KEY, name TEXT, description TEXT)")
        db.execute("INSERT INTO project VALUES (1, 'before', 'keep me')")
    with TestClient(application(path)) as client, closing(sqlite3.connect(path)) as observer:
        yield client, observer
