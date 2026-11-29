import json
import os
from typing import Literal
from app.agent.lineage import check_patch_lineage
from app.agent.repositories import binding, revision, RepositoryError
from app.agent.workspace import workspace
from app.agent.triage import compile_bug_spec
from app.agent.memory import retrieve_repair_memories
from app.models import IssueComment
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


class Triage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repository: str | None = None
    use_llm: bool = False
    post_questions_as_comment: bool = False


@router.post("/projects/{project_id}/issues/{issue_id}/triage")
def triage_issue(project_id: int, issue_id: int, data: Triage, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user), llm=Depends(get_llm)):
    issue = authorize(db, user, project_id, issue_id)
    repository = data.repository
    if repository is None:
        registry = json.loads(os.getenv("BUGFLOW_AGENT_REPOSITORIES", "{}"))
        names = [name for name, entry in registry.items() if entry["project_id"] == project_id]
        if len(names) != 1:
            raise HTTPException(422, "Specify one project repository")
        repository = names[0]
    comments = db.scalars(select(IssueComment.body).where(IssueComment.issue_id == issue_id,
        ~IssueComment.body.startswith("[Triage Clarification]")).order_by(IssueComment.id.desc()).limit(20))
    evidence = "\n".join([issue.title, issue.description or "", *reversed(list(comments))])
    try:
        repo = binding(project_id, repository)
        head = revision(repo)
        with workspace(repo, head) as (path, files):
            spec = compile_bug_spec(path, files, evidence, related=related(db, user, project_id, evidence, issue_id, embeddings=False),
                                    memories=retrieve_repair_memories(db, project_id, evidence, embeddings=False),
                                    use_llm=data.use_llm, llm=llm)
    except RepositoryError as exc:
        raise HTTPException(409, "Repository unavailable") from exc
    if data.post_questions_as_comment and spec["clarifying_questions"]:
        body = "[Triage Clarification]\n" + "\n".join("- " + q for q in spec["clarifying_questions"])
        if not db.scalar(select(IssueComment.id).where(IssueComment.issue_id == issue_id, IssueComment.body == body)):
            db.add(IssueComment(issue_id=issue_id, author_id=user.id, body=body))
            db.commit()
    return {**spec, "revision": head, "repository": repository}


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


@router.get("/tasks/{task_id}/lineage")
def lineage(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id)
    try:
        return check_patch_lineage(task, db)
    except RepositoryError as exc:
        raise HTTPException(409, "Repository unavailable") from exc


@router.get("/tasks/{task_id}/patch")
def export_patch(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_access(db, user, task_id)
    if task.status != "succeeded" or task.decision == "rejected" or not (task.report or {}).get("diff"):
        raise HTTPException(409, "A successful exportable patch is required")
    info = lineage(task_id, db, user)
    link = db.get(IssueTaskLink, task_id)
    subject = f"Fix Issue #{link.issue_id}" if link else f"Fix task {task_id}"
    validation = task.report.get("independent_validation", "not_run")
    header = (f"Subject: [PATCH] {subject}\nBase-Commit: {task.revision}\n"
              f"Patch-SHA256: {info['patch_sha256']}\nValidation: {validation}\n\n")
    return {**info, "filename": f"{task_id}.patch", "patch": header + task.report["diff"]}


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
