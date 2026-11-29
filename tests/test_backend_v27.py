from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.agent.models import AgentTrace, DebugLease, DebugTask, IssueTaskLink
from app.agent.prune import prune
from app.agent.service import issue_data
from app.database import Base, configure_sqlite, get_db
from app.main import app
from app.models import Issue, IssueComment
from test_issues import add_member, auth_headers, create_issue, create_project


@pytest.fixture
def site(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    configure_sqlite(engine)
    Base.metadata.create_all(engine)

    def sessions():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = sessions
    try:
        with TestClient(app) as client:
            user, headers = auth_headers(client, "owner")
            project = create_project(client, headers)
            yield client, engine, project["id"], user["id"], headers
    finally:
        app.dependency_overrides.pop(get_db)
        engine.dispose()


def test_wal_concurrent_http(site):
    client, engine, project, _, headers = site
    with engine.connect() as conn:
        for key, expected in (("journal_mode", "wal"), ("foreign_keys", 1), ("busy_timeout", 5000), ("synchronous", 1)):
            assert conn.exec_driver_sql(f"PRAGMA {key}").scalar() == expected
    issue = create_issue(client, project, headers).json()
    url = f"/issues/{issue['id']}"
    barrier = Barrier(4)

    def advance(_):
        barrier.wait(timeout=10)
        return client.patch(url + "/status", headers=headers,
                            json={"status": "in_progress", "expected_status": "open"}).status_code

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(advance, range(4))) == [200, 409, 409, 409]
    assert client.patch(url, headers=headers, json={"title": "stale", "expected_updated_at": issue["updated_at"]}).status_code == 409
    token = client.get(url, headers=headers).json()["updated_at"]
    assert client.patch(url, headers=headers, json={"title": "fresh", "expected_updated_at": token}).status_code == 200


def test_filters_and_removal(site):
    client, _, project, owner, headers = site
    member, _ = auth_headers(client, "member")
    uid = member["id"]
    add_member(client, project, "member", headers)
    ids = []
    for priority, assignee, title in (("low", uid, "X%_"), ("urgent", uid, "x%_"),
                                      ("urgent", uid, "X%_"), ("urgent", owner, "X%_"),
                                      ("urgent", uid, "X12"), ("urgent", uid, "X%_")):
        ids.append(create_issue(client, project, headers, priority=priority, assignee_id=assignee, title=title).json()["id"])
    for status in ("in_progress", "resolved", "closed"):
        assert client.patch(f"/issues/{ids[-1]}/status", headers=headers, json={"status": status}).status_code == 200
    url = f"/projects/{project}/issues"
    params = dict(status="open", assignee_id=uid, q="x%_", sort="priority_desc", limit=2, offset=1)
    response = client.get(url, headers=headers, params=params)
    assert response.headers["X-Total-Count"] == "3"
    assert [i["id"] for i in response.json()] == [ids[2], ids[0]]
    response = client.get(url, headers=headers, params=dict(params, priority="urgent", offset=8))
    assert response.headers["X-Total-Count"] == "2" and response.json() == []
    assert client.delete(f"/projects/{project}/members/{uid}", headers=headers).status_code == 200
    assert [i["assignee_id"] for i in client.get(url, headers=headers).json()] == [None, None, None, owner, None, uid]


@pytest.mark.parametrize("delete_project", [True, False])
def test_comment_access_and_cascade(site, delete_project):
    client, engine, project, owner, headers = site
    issue = create_issue(client, project, headers).json()
    iid = issue["id"]
    url = f"/issues/{iid}/comments"
    _, outsider = auth_headers(client, "outsider")
    assert client.post(url, headers=outsider, json={"body": "hello"}).status_code == 403
    assert client.get(url, headers=outsider).status_code == 403
    for invalid in ("   ", "a" * 2001):
        assert client.post(url, headers=headers, json={"body": invalid}).status_code == 422
    for i in range(12):
        body = str(i) + "a" * 500
        response = client.post(url, headers=headers, json={"body": " " + body + " "})
        assert response.status_code == 201 and response.json()["body"] == body
    page = client.get(url, headers=headers, params={"limit": 1, "offset": 1}).json()
    assert len(page) == 1 and page[0]["body"].startswith("1a")
    with Session(engine) as db:
        item = db.get(Issue, iid)
        comments = issue_data(item, db)["comments"]
        assert comments == [dict(author_id=owner, body=(str(i) + "a" * 500)[:400]) for i in reversed(range(2, 12))]
        task = DebugTask(project_id=project, requester_id=owner, repository="repo", revision="abc", reason="test")
        db.add(task)
        db.flush()
        db.add_all([IssueTaskLink(task_id=task.id, issue_id=iid, issue_created_at=item.created_at),
                    DebugLease(task_id=task.id, token="t", expires_at=0), AgentTrace(project_id=project, user_id=owner)])
        db.commit()
    target = f"/projects/{project}" if delete_project else f"/issues/{iid}"
    assert client.delete(target, headers=headers).status_code == 200
    with Session(engine) as db:
        for model in (IssueComment, IssueTaskLink, DebugTask, DebugLease, AgentTrace):
            count = db.scalar(select(func.count()).select_from(model))
            assert count == int(not delete_project and model in (DebugTask, DebugLease, AgentTrace))


def test_storage_compaction(site):
    _, engine, project, owner, _ = site
    audit = dict(usage={"tokens": 3}, validation="passed", independent_validation="passed", summary="ok")
    report = dict(audit, baseline={"exit_code": 1, "output": "a" * 200000},
                  tests=[{"exit_code": 0, "output": "b" * 200000}], diff="d" * 5000)
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        for name, status, age in (("old", "succeeded", 31), ("recent", "failed", 1), ("active", "running", 45)):
            db.add(DebugTask(id=name, project_id=project, requester_id=owner, repository="repo", revision="a",
                             reason="test", status=status, created_at=now - timedelta(days=age), report=report))
        db.add_all([AgentTrace(project_id=project, user_id=owner, status=s) for s in ("running", "failed")])
        db.commit()

    def size():
        engine.dispose()
        return Path(engine.url.database).stat().st_size

    before = size()
    assert prune(engine, dry_run=True, vacuum=True, prune_traces=True) == (1, 1)
    assert size() == before
    assert prune(engine, vacuum=True, prune_traces=True) == (1, 1)
    after = size()
    print(f"SQLite bytes: {before} -> {after}")
    assert after < before
    assert prune(engine, prune_traces=True) == (0, 0)
    with Session(engine) as db:
        assert db.get(DebugTask, "old").report == dict(audit, compacted=True, baseline={"exit_code": 1},
                                                       tests=[{"exit_code": 0}], diff="d" * 4000)
        for name in ("recent", "active"):
            assert db.get(DebugTask, name).report == report
        assert db.scalars(select(AgentTrace.status)).all() == ["running"]

def test_additive_init_on_legacy_copy(tmp_path):
    import os
    import subprocess
    import sys

    path = tmp_path / "legacy.db"
    url = f"sqlite:///{path}"
    engine = create_engine(url)
    for model in (Base.metadata.tables["users"], Base.metadata.tables["projects"],
                  Base.metadata.tables["project_members"]):
        model.create(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE issues (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR(200) NOT NULL, "
            "description TEXT, status VARCHAR(30) NOT NULL, priority VARCHAR(20) NOT NULL, "
            "project_id INTEGER NOT NULL REFERENCES projects (id), "
            "creator_id INTEGER NOT NULL REFERENCES users (id), "
            "assignee_id INTEGER REFERENCES users (id), "
            "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
        )
        original = conn.exec_driver_sql("PRAGMA table_info(issues)").all()
        assert original
    env = dict(os.environ, BUGFLOW_DATABASE_URL=url)
    for _ in range(2):
        subprocess.run([sys.executable, "-m", "app.agent.init_db"], env=env, check=True)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA table_info(issues)").all() == original
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM issue_comments").scalar() == 0
        plan = conn.exec_driver_sql("EXPLAIN QUERY PLAN SELECT id FROM issues WHERE project_id=1 "
                                    "AND status='open' ORDER BY id LIMIT 50").all()
        assert any("ix_issues_project_status_id" in row[-1] for row in plan)
    engine.dispose()
