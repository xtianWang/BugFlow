import sqlite3
from contextlib import closing

from fastapi import HTTPException

from app.constants import permits


def transition(path, issue_id, status):
    with closing(sqlite3.connect(path)) as db, db:
        row = db.execute("SELECT status FROM issues WHERE id = ?", (issue_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        if not permits(row[0], status):
            raise HTTPException(409)
        db.execute("UPDATE issues SET status = ? WHERE id = ?", (status, issue_id))
    return {"status": status}
