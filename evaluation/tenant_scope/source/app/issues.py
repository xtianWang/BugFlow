import sqlite3
from contextlib import closing

from fastapi import FastAPI, Header
from pydantic import BaseModel

from app.auth import require_member
from app.storage import update_title


class Edit(BaseModel):
    title: str


def application(path):
    api = FastAPI()

    @api.patch("/projects/{project_id}/issues/{issue_id}")
    def patch(project_id: int, issue_id: int, data: Edit, x_member: str = Header()):
        with closing(sqlite3.connect(path)) as db, db:
            require_member(db, project_id, x_member)
            return update_title(db, project_id, issue_id, data.title)

    return api
