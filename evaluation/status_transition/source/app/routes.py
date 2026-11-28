from fastapi import FastAPI
from pydantic import BaseModel

from app.repository import transition


class Transition(BaseModel):
    status: str


def application(path):
    api = FastAPI()

    @api.patch("/issues/{issue_id}")
    def change_status(issue_id: int, data: Transition):
        return transition(path, issue_id, data.status)

    return api
