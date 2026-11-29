"""Offline, deterministic project-isolated retrieval ablation."""

import re
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Issue, IssueComment, Project, User
from app.agent.history import related
from app.agent.models import DebugTask, IssueTaskLink, RepairMemory

# title, body, recent comment
CORPUS = [
    ("描述清空", "编辑后保存空值", "PATCH app/issues.py discards omitted keys"),
    (
        "列表排序不稳",
        "pagination under equal timestamps",
        "stable_order_by needed in app/paging.py",
    ),
    (
        "状态流转错误",
        "cannot skip intermediate stage",
        "expected_status guard never checked",
    ),
    ("重复申请", "capacity exceeded", "IntegrityError at app/enrol.py"),
    ("Worker lease lost", "heartbeat never renewed", "renew_lease misses deadline"),
    (
        "删除项目失败",
        "cascade lost child rows",
        "foreign_key constraint in app/projects.py",
    ),
    (
        "权限范围错误",
        "another tenant sees attachments",
        "GET /attachments/{id} should return 404",
    ),
    ("登录过期", "refresh session after expiry", "jwt signature check"),
]
# 1-based issue number, or None for a required abstention
QUERIES = [
    ("备注置空", 1),
    ("翻页时同一条又出现了", 2),
    ("工单怎么能跳级", 3),
    ("duplicate", 4),
    ("超时后谁来续租", 5),
    ("删掉父记录后外键报错", 6),
    ("越权读取附件", 7),
    ("登陆失效", 8),
    ("stable_order_by app/paging.py", 2),
    ("IntegrityError app/enrol.py", 4),
    ("expected_status", 3),
    ("avoid rejected blanket_reset", 1),
    ("GET /attachments/{id}", 7),
    ("renew_lease", 5),
    ("quasar_private_marker", None),
    ("小提琴调音", None),
]
BASIC = (
    ("描述", "说明", "备注", "description"),
    ("清空", "置空", "null"),
    ("丢失", "消失", "不见"),
    ("登录", "登陆", "login"),
    ("过期", "失效", "expired"),
    ("名额", "容量", "capacity"),
    ("重复", "重复提交", "duplicate"),
    ("权限", "授权", "permission"),
)


def seed(db):
    user = User(username="benchmark", password_hash="unused")
    db.add(user)
    db.flush()
    for pid in (1, 2):
        db.add(Project(id=pid, name=f"project {pid}", owner_id=user.id))
        db.flush()
        for title, body, comment in CORPUS:
            issue = Issue(
                title=title,
                description=body if pid == 1 else body + " quasar_private_marker",
                project_id=pid,
                creator_id=user.id,
            )
            db.add(issue)
            db.flush()
            db.add(IssueComment(issue_id=issue.id, author_id=user.id, body=comment))
            if title == CORPUS[0][0]:
                task = DebugTask(
                    project_id=pid,
                    requester_id=user.id,
                    repository="demo",
                    revision="a" * 40,
                    reason=title,
                    status="succeeded",
                    decision="rejected",
                )
                db.add(task)
                db.flush()
                db.add(
                    IssueTaskLink(
                        task_id=task.id,
                        issue_id=issue.id,
                        issue_created_at=issue.created_at,
                    )
                )
                db.add(
                    RepairMemory(
                        task_id=task.id,
                        issue_id=issue.id,
                        project_id=pid,
                        polarity="negative",
                        trust_level="owner_rejected",
                        lesson="Owner rejected blanket_reset of omitted fields",
                    )
                )
    db.commit()
    return user


def baseline(db, query, expand):
    def words(text):
        text = text.casefold()
        result = set(re.findall(r"[a-z0-9_]+", text))
        for segment in re.findall(r"[\u3400-\u9fff]+", text):
            result.update(segment[i : i + 2] for i in range(len(segment) - 1))
        if expand:
            for group in BASIC:
                if result.intersection(group) or any(
                    len(term) > 2 and term in text for term in group
                ):
                    result.add(group[0])
        return result

    q = words(query)
    scores = []
    for issue in db.scalars(select(Issue).where(Issue.project_id == 1)):
        title, body = words(issue.title), words(issue.description)
        score = (
            3 * len(q & title) + 2 * len(q & body)
            if expand
            else len(q & (title | body))
        )
        if score:
            scores.append((-score, issue.id))
    return [key for _, key in sorted(scores)[:5]]


def run():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    results = {}
    try:
        with (
            Session(engine) as db,
            patch.dict("os.environ", BUGFLOW_EMBEDDING_MODEL=""),
        ):
            user = seed(db)
            allowed = set(db.scalars(select(Issue.id).where(Issue.project_id == 1)))
            for mode in ("lexical_only", "v23_synonym", "v30_hybrid_rag"):
                hits = recall = rr = leaks = abstentions = elapsed = 0
                for query, gold in QUERIES:
                    start = perf_counter()
                    rows = (
                        [r["issue_id"] for r in related(db, user, 1, query)]
                        if mode == "v30_hybrid_rag"
                        else baseline(db, query, mode == "v23_synonym")
                    )
                    elapsed += perf_counter() - start
                    leaks += bool(set(rows) - allowed)
                    if gold is None:
                        abstentions += not rows
                    elif gold in rows:
                        pos = rows.index(gold) + 1
                        hits += pos == 1
                        recall += pos <= 3
                        rr += 1 / pos
                answerable = sum(g is not None for _, g in QUERIES)
                results[mode] = {
                    "Hit@1": hits / answerable,
                    "Recall@3": recall / answerable,
                    "MRR": rr / answerable,
                    "CrossProjectLeakRate": leaks / len(QUERIES),
                    "abstentions": abstentions,
                    "avg_ms": 1000 * elapsed / len(QUERIES),
                }
    finally:
        engine.dispose()
    return results
