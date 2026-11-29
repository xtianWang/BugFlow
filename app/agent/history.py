"""Authorized hybrid Issue retrieval with linked repair evidence."""

from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import select, func

from app.models import Issue, IssueComment
from app.permissions import get_project_or_404, require_project_access
from app.agent.models import DebugTask, IssueTaskLink, RepairMemory
from app.agent.rag import rank, symbols, tokens


def terms(text, expand=True):
    return set(tokens(text, expand))


def authorize(db, user, project_id, issue_id=None):
    require_project_access(db, get_project_or_404(db, project_id), user)
    if issue_id is not None:
        issue = db.scalar(
            select(Issue).where(Issue.project_id == project_id, Issue.id == issue_id)
        )
        if issue is None:
            raise HTTPException(404, "Issue not found in current project")
        return issue


def related(db, user, project_id, query, exclude=None, *, expand=True, embeddings=True):
    authorize(db, user, project_id, exclude)
    query_terms = terms(query, expand)
    if not query_terms and not symbols(query):
        return []
    stmt = select(Issue.id, Issue.title, func.substr(Issue.description, 1, 2000)).where(
        Issue.project_id == project_id
    )
    reports = defaultdict(list)
    signatures = defaultdict(set)
    summary = func.substr(DebugTask.report["summary"].as_string(), 1, 600)
    tasks = (
        select(
            Issue.id,
            DebugTask.id,
            DebugTask.status,
            DebugTask.decision,
            DebugTask.report["independent_validation"].as_string(),
            summary,
            func.substr(DebugTask.report["diff"].as_string(), 1, 100000),
        )
        .select_from(IssueTaskLink)
        .join(Issue, Issue.id == IssueTaskLink.issue_id)
        .join(DebugTask, DebugTask.id == IssueTaskLink.task_id)
        .where(
            Issue.project_id == project_id,
            DebugTask.project_id == project_id,
            Issue.created_at == IssueTaskLink.issue_created_at,
        )
        .order_by(DebugTask.created_at.desc(), DebugTask.id)
    )
    linked_tasks = {}
    for issue_id, task_id, status, decision, validation, excerpt, patch in db.execute(
        tasks
    ):
        linked_tasks[task_id] = issue_id
        signatures[issue_id].update(symbols(patch or ""))
        reports[issue_id].append(
            dict(
                task_id=task_id,
                url=f"/agent/tasks/{task_id}",
                status=status,
                decision=decision,
                independent_validation=validation or "not_run",
                summary=excerpt or "",
            )
        )
    comments = defaultdict(list)
    recent = (
        select(
            IssueComment.issue_id,
            IssueComment.body,
            func.row_number()
            .over(partition_by=IssueComment.issue_id, order_by=IssueComment.id.desc())
            .label("position"),
        )
        .join(Issue, Issue.id == IssueComment.issue_id)
        .where(Issue.project_id == project_id)
        .subquery()
    )
    for issue_id, body in db.execute(
        select(recent.c.issue_id, recent.c.body)
        .where(recent.c.position <= 5)
        .order_by(recent.c.position)
    ):
        comments[issue_id].append(body)
    memories = defaultdict(list)
    for card in db.scalars(
        select(RepairMemory).where(RepairMemory.project_id == project_id)
    ):
        if (
            card.issue_id is not None
            and linked_tasks.get(card.task_id) == card.issue_id
        ):
            memories[card.issue_id].append(
                {
                    k: getattr(card, k)
                    for k in ("task_id", "polarity", "trust_level", "lesson")
                }
            )
    docs, items = {}, {}
    for key, title, body in db.execute(stmt):
        if key == exclude:
            continue
        history = reports[key]
        history.sort(
            key=lambda r: len(query_terms & terms(r["summary"], expand)), reverse=True
        )
        fields = [(title, 3), (body or "", 2)]
        fields.extend((c, 1.5) for c in comments[key])
        fields.extend((r["summary"], 1) for r in history)
        fields.extend((m["lesson"], 1) for m in memories[key])
        if signatures[key]:
            fields.append((" ".join(sorted(signatures[key])), 1))
        docs[key] = fields
        items[key] = dict(
            issue_id=key,
            title=title,
            url=f"/issues/{key}",
            excerpt=(body or "")[:240],
            reports=history[:2],
            memories=memories[key][:4],
            comments_matched=[
                c[:240] for c in comments[key] if query_terms & terms(c, expand)
            ],
        )
    return [items[k] | details for k, details in rank(query, docs, expand, embeddings=embeddings)[:5]]
