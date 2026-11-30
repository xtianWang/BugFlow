import json
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.agent.repositories import git
from app.database import configure_sqlite, get_db
from app.main import app
from app.models import Issue, Project, User


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    root = tmp_path_factory.mktemp("ui demo")
    db, repo = root / "demo.db", root / "repo"
    script = Path(__file__).resolve().parents[1] / "scripts/demo_seed.py"
    cmd = [sys.executable, str(script), "--db", str(db), "--repo", str(repo)]
    for args in ([], ["--reset"], ["--no-reset"]):
        result = subprocess.run(cmd + args, cwd=root, capture_output=True, text=True, check=True)
        assert "BUGFLOW_AGENT_REPOSITORIES" in result.stdout
    engine = create_engine(URL.create("sqlite", database=str(db)))
    configure_sqlite(engine)
    with Session(engine) as session:
        dev = session.scalar(select(User).where(User.username == "dev@bugflow.dev"))
        session.add(Project(name="Private", owner_id=dev.id))
        session.commit()
    yield engine, repo
    engine.dispose()


@pytest.fixture
def api(seeded, monkeypatch):
    engine, repo = seeded
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"core": {"project_id": 1, "path": str(repo)}}))
    def session():
        with Session(engine) as db:
            yield db
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    with TestClient(app) as client:
        yield client


def login(api, role):
    response = api.post("/auth/login", json={"username": role + "@bugflow.dev", "password": "demo123456"})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


@pytest.mark.parametrize("resource", ["tasks", "memories"])
def test_project_access(api, resource):
    def url(project):
        return f"/agent/projects/{project}/{resource}"
    owner, dev = login(api, "owner"), login(api, "dev")
    assert api.get(url(1)).status_code == 401
    assert api.get(url(1), headers=dev).json()
    assert api.get(url(2), headers=dev).json() == []
    assert api.get(url(2), headers=owner).status_code == 403
    assert api.get(url(999), headers=owner).status_code == 404


def test_task_filters_and_lineage(api):
    headers = login(api, "dev")
    url = "/agent/projects/1/tasks"
    tasks = api.get(url, headers=headers).json()
    ids = [t["id"] for t in tasks]
    assert len(ids) == 4 and ids == sorted(ids, reverse=True)
    review, = api.get(url, headers=headers, params={"issue_id": 3, "status": "succeeded"}).json()
    assert review["candidate_passed"] and review["independent_passed"] and review["total_tokens"] == 396
    assert review["review_status"] is None
    lineage = api.get(f"/agent/tasks/{review['id']}/lineage", headers=headers).json()
    assert lineage["drift_status"] == "up_to_date"
    assert review["base_commit"] == lineage["current_head"]
    pending, = api.get(url, headers=headers, params={"status": "awaiting_authorization"}).json()
    assert pending["approved_by"] is None
    assert api.get(url, headers=headers, params={"issue_id": 3, "status": pending["status"]}).json() == []
    approve = f"/agent/tasks/{pending['id']}/approve"
    payload = {"authorize_code_execution": True, "revision": pending["base_commit"]}
    assert api.post(approve, headers=headers, json=payload).status_code == 403
    owner = login(api, "owner")
    assert api.post(approve, headers=owner, json={**payload, "revision": "0" * 40}).status_code == 409
    assert api.post(approve, headers=owner, json=payload).json() == {"status": "queued"}


def test_memory_filters(api):
    url = "/agent/projects/1/memories"
    headers = login(api, "owner")
    rows = api.get(url, headers=headers).json()
    assert len(rows) == 3 and rows == sorted(rows, key=lambda m: m["id"], reverse=True)
    for kind, count in [("negative", 1), ("positive", 2)]:
        filtered = api.get(url, headers=headers, params={"kind": kind}).json()
        assert filtered == [m for m in rows if m["is_negative"] == (kind == "negative")]
        assert len(filtered) == count
    assert all(m["review_note"] for m in rows if m["is_negative"])


def test_demo_repo_triage_and_ui(api, seeded):
    engine, repo = seeded
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "branch", "--show-current").strip() == "main"
    with Session(engine) as db:
        assert len(db.scalars(select(Issue)).all()) == 4
        assert db.connection().exec_driver_sql("PRAGMA foreign_key_check").all() == []
    headers = login(api, "owner")
    for issue, needs_info in [(1, True), (2, False)]:
        result = api.post(f"/agent/projects/1/issues/{issue}/triage", json={}, headers=headers).json()
        assert result["needs_clarification"] is needs_info
        assert result["candidate_modules"] and bool(result["clarifying_questions"]) is needs_info
    for path in ("/ui", "/ui/"):
        response = api.get(path)
        assert response.status_code == 200 and "text/html" in response.headers["content-type"]
        assert "BugFlow Console" in response.text


@pytest.mark.parametrize(("path", "types"), [
    ("/ui/", {"text/html"}),
    ("/ui/styles.css", {"text/css"}),
    ("/ui/app.js", {"application/javascript", "text/javascript"}),
])
def test_console_assets(api, path, types):
    response = api.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] in types


def test_offline_task_submission(api):
    dev = login(api, "dev")
    payload = {"issue_id": 2, "repository": "core", "reason": "Investigate issue"}
    response = api.post("/agent/projects/1/tasks", headers=dev, json=payload)
    assert response.status_code == 201
    task = response.json()
    assert task["status"] == "awaiting_authorization"
    approval = {"authorize_code_execution": True, "revision": task["revision"]}
    url = f"/agent/tasks/{task['id']}/approve"
    assert api.post(url, headers=dev, json=approval).status_code == 403
    assert api.post(url, headers=login(api, "owner"), json=approval).json() == {"status": "queued"}


def test_seed_rejects_protected_name(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/demo_seed.py"
    repo = tmp_path / "repo"
    protected = tmp_path / "bugflow.db"
    result = subprocess.run([sys.executable, str(script), "--db", str(protected), "--repo", str(repo)],
                            capture_output=True, text=True)
    assert result.returncode != 0 and "separate demo database" in result.stderr
    assert not protected.exists() and not repo.exists()
