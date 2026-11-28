"""Project-scoped lexical retrieval with transparent domain synonym expansion."""
import re
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import select, func

from app.models import Issue
from app.permissions import get_project_or_404, require_project_access
from app.agent.models import DebugTask, IssueTaskLink


GROUPS = (
    ("描述", "说明", "备注", "description"), ("清空", "置空", "null"),
    ("丢失", "消失", "不见"), ("登录", "登陆", "login"),
    ("过期", "失效", "expired"), ("名额", "容量", "capacity"),
    ("重复", "重复提交", "duplicate"), ("权限", "授权", "permission"),
)


def terms(text, expand=True):
    text = text.casefold()
    words = set(re.findall(r"[a-z0-9_]+", text))
    for segment in re.findall(r"[\u3400-\u9fff]+", text):
        words.update(segment[i:i + 2] for i in range(len(segment) - 1))
    if expand:
        for canonical, *aliases in GROUPS:
            if any(term in words or (len(term) > 2 and term in text)
                   for term in (canonical, *aliases)):
                words.add(canonical)
    return words


def authorize(db, user, project_id, issue_id=None):
    require_project_access(db, get_project_or_404(db, project_id), user)
    if issue_id is not None:
        issue = db.scalar(select(Issue).where(Issue.project_id == project_id, Issue.id == issue_id))
        if issue is None:
            raise HTTPException(404, "Issue not found in current project")
        return issue


def related(db, user, project_id, query, exclude=None, *, expand=True):
    authorize(db, user, project_id, exclude)
    query_terms = terms(query, expand)
    if not query_terms:
        return []
    stmt = select(Issue.id, Issue.title, func.substr(Issue.description, 1, 2000)).where(
        Issue.project_id == project_id)
    reports = defaultdict(list)
    summary = func.substr(DebugTask.report["summary"].as_string(), 1, 600)
    tasks = select(Issue.id, DebugTask.id, DebugTask.status, DebugTask.decision,
                   DebugTask.report["independent_validation"].as_string(), summary).select_from(
        IssueTaskLink).join(Issue, Issue.id == IssueTaskLink.issue_id).join(
        DebugTask, DebugTask.id == IssueTaskLink.task_id).where(
        Issue.project_id == project_id, DebugTask.project_id == project_id,
        Issue.created_at == IssueTaskLink.issue_created_at).order_by(DebugTask.created_at.desc(), DebugTask.id)
    for issue_id, task_id, status, decision, validation, excerpt in db.execute(tasks):
        reports[issue_id].append(dict(task_id=task_id, url=f"/agent/tasks/{task_id}", status=status,
                                      decision=decision, independent_validation=validation or "not_run",
                                      summary=excerpt or ""))
    ranked = []
    for issue_id, title, description in db.execute(stmt):
        if issue_id == exclude:
            continue
        history = reports[issue_id]
        title_hits = query_terms & terms(title, expand)
        body_hits = query_terms & terms(description or "", expand)
        def matches(report):
            return query_terms & terms(report["summary"], expand)
        history.sort(key=lambda report: len(matches(report)), reverse=True)
        report_hits = matches(history[0]) if history else set()
        hits = title_hits | body_hits | report_hits
        if hits:
            score = 3 * len(title_hits) + 2 * len(body_hits) + len(report_hits)
            ranked.append((score, issue_id, dict(issue_id=issue_id, title=title,
                url=f"/issues/{issue_id}", matched_terms=sorted(hits), excerpt=(description or "")[:240],
                reports=history[:2])))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [item for _, _, item in ranked[:5]]
