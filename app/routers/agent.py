from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.database import get_db
from app.dependencies import get_current_user
from app.models import User
from app.permissions import get_project_or_404, require_project_access, require_project_owner
from app.agent.llm import LLM
from app.agent.models import AgentTrace, DebugTask, IssueTaskLink
from app.agent.service import run_chat
from app.agent.memory import prepare_memory, search
from app.agent.history import authorize, related

router = APIRouter(prefix="/agent", tags=["agent"])


def get_llm():
    return LLM()


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int
    issue_id: int | None = Field(default=None, gt=0)
    message: str = Field(min_length=1, max_length=4000)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authorize_code_execution: Literal[True]
    revision: str


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_note: str | None = Field(default=None, max_length=600)
    decision: Literal["accepted", "rejected"]


def task_access(db, user, task_id, owner=False):
    task = db.get(DebugTask, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    project = get_project_or_404(db, task.project_id)
    require_project_access(db, project, user)
    if owner:
        require_project_owner(project, user)
    return task


@router.post("/chat")
def chat(data: Chat, db: Session = Depends(get_db),
         user: User = Depends(get_current_user), llm=Depends(get_llm)):
    return run_chat(db, user, data.project_id, data.message, llm, data.issue_id)


@router.get("/projects/{project_id}/memories")
def memories(project_id: int, q: str | None = None, polarity: Literal["positive", "negative"] | None = None,
             limit: int = Query(20, ge=1, le=50), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    authorize(db, user, project_id)
    return search(db, project_id, q, polarity, limit)


@router.get("/projects/{project_id}/related-issues")
def related_issues(project_id: int, q: str = Query(min_length=1, max_length=200),
                   issue_id: int | None = Query(default=None, gt=0),
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return related(db, user, project_id, q, issue_id)


@router.get("/projects/{project_id}/issues/{issue_id}/debug-history")
def debug_history(project_id: int, issue_id: int, offset: int = Query(default=0, ge=0),
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    issue = authorize(db, user, project_id, issue_id)
    rows = db.execute(select(DebugTask.id, DebugTask.status, DebugTask.decision, DebugTask.created_at,
                             DebugTask.report["independent_validation"].as_string())
                      .join(IssueTaskLink, IssueTaskLink.task_id == DebugTask.id)
                      .where(DebugTask.project_id == project_id, IssueTaskLink.issue_id == issue.id,
                             IssueTaskLink.issue_created_at == issue.created_at)
                      .order_by(DebugTask.created_at.desc(), DebugTask.id).offset(offset).limit(50))
    return [dict(task_id=id_, url=f"/agent/tasks/{id_}", status=status, decision=decision,
                 created_at=created, independent_validation=validation or "not_run")
            for id_, status, decision, created, validation in rows]


@router.get("/tasks/{task_id}")
def get_task(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id)
    return {k: getattr(task, k) for k in ("id", "project_id", "repository", "revision", "reason",
                                          "status", "decision", "report", "approver_id")}


@router.post("/tasks/{task_id}/approve")
def approve(task_id: str, data: Approval, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id, owner=True)
    if data.revision != task.revision:
        raise HTTPException(409, "Review the exact task revision before approval")
    changed = db.execute(update(DebugTask).where(DebugTask.id == task.id,
        DebugTask.status == "awaiting_authorization").values(status="queued", approver_id=user.id))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Task already decided")
    db.commit()
    return {"status": "queued"}


@router.post("/tasks/{task_id}/cancel")
def cancel(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id, owner=True)
    changed = db.execute(update(DebugTask).where(DebugTask.id == task.id,
        DebugTask.status.in_(["awaiting_authorization", "queued", "running"])).values(status="cancelled"))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Task is terminal")
    db.commit()
    return {"status": "cancelled"}


@router.post("/tasks/{task_id}/review")
def review(task_id: str, data: Review, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id, owner=True)
    if task.status != "succeeded" or task.decision is not None:
        raise HTTPException(409, "Only an unreviewed successful report can be reviewed")
    memory = prepare_memory(db, task, task.status, task.report, data.decision, data.review_note)
    changed = db.execute(update(DebugTask).where(DebugTask.id == task.id,
        DebugTask.status == "succeeded", DebugTask.decision.is_(None)).values(decision=data.decision))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Report already reviewed")
    db.merge(memory)
    db.commit()
    return {"decision": data.decision, "applied_to_original": False}


@router.get("/traces/{trace_id}")
def get_trace(trace_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    trace = db.get(AgentTrace, trace_id)
    if trace is None:
        raise HTTPException(404, "Trace not found")
    require_project_access(db, get_project_or_404(db, trace.project_id), user)
    return {"id": trace.id, "status": trace.status, "events": trace.events}
