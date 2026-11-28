import sqlite3
from contextlib import closing

from fastapi import FastAPI
from pydantic import BaseModel


class Update(BaseModel):
    name: str | None = None
    description: str | None = None


def application(database):
    api = FastAPI()

    @api.patch("/projects/1")
    def update(data: Update):
        changes = data.model_dump(exclude_none=True)
        with closing(sqlite3.connect(database)) as db, db:
            for field, value in changes.items():
                db.execute(f"UPDATE project SET {field} = ? WHERE id = 1", (value,))
            name, description = db.execute("SELECT name, description FROM project WHERE id=1").fetchone()
        return {"name": name, "description": description}

    return api
