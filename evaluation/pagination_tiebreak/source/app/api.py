from fastapi import FastAPI, Query

from app.db import connect
from app.queries import list_issues


def application(path):
    api = FastAPI()

    @api.get("/issues")
    def issues(status: str | None = None, limit: int = Query(20, ge=1), offset: int = Query(0, ge=0)):
        with connect(path) as db:
            return list_issues(db, status, limit, offset)

    return api
