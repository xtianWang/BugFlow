import hashlib
import json

import pytest
from evaluation.cases import CASES
from app.agent.debug import debug, extract_failure_digest
from app.agent.repositories import git
from app.agent.workspace import workspace, diff
from app.agent.triage import compile_bug_spec
from app.agent.models import DebugTask
from app.models import IssueComment
from app.security import create_access_token
from test_agent import call, ScriptedLLM
from test_agent_execution import repository, EvidenceStub
from test_mcp_server import world


@pytest.mark.parametrize("name,top,edges", [
    ("status_transition", {"app/constants.py", "app/repository.py"},
     [("app/routes.py", "app/repository.py"), ("app/repository.py", "app/constants.py")]),
    ("pagination_tiebreak", {"app/api.py", "app/queries.py"}, [("app/api.py", "app/queries.py")]),
])
def test_locator(name, top, edges):
    case = CASES[name]
    path = case.directory / "source"
    files = [p.relative_to(path).as_posix() for p in path.rglob("*.py")]
    spec = compile_bug_spec(path, files, case.title + "\n" + case.description)
    assert spec["clarity"] == "ready" and spec["usage"]["requests"] == 0
    rows = spec["candidate_modules"]
    assert {r["path"] for r in rows[:2]} == top
    graph = {r["path"]: r["imports"] for r in rows}
    assert all(b in graph[a] for a, b in edges)


def test_triage_discussion(world, repository, monkeypatch, client, db_session):
    tool, user, _, project, _, issue, _ = world
    issue.title = "接口好像有点问题"
    db_session.commit()
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"repo": dict(project_id=project.id, path=str(repository[0]))}))
    args = dict(project_id=project.id, issue_id=issue.id)
    assert tool("triage_issue", **args)["clarity"] == "needs_clarification"
    headers = {"Authorization": "Bearer " + create_access_token(user.id)}
    url = f"/agent/projects/{project.id}/issues/{issue.id}/triage"
    spec = client.post(url, headers=headers, json={"post_questions_as_comment": True}).json()
    assert spec["clarifying_questions"] and spec["usage"]["total_tokens"] == 0
    assert db_session.query(IssueComment).one().body.startswith("[Triage Clarification]")
    db_session.add(IssueComment(author_id=user.id, issue_id=issue.id,
                                body="With add(2, 1) the result is 1. Expected 3."))
    db_session.commit()
    assert client.post(url, headers=headers, json={}).json()["clarity"] == "ready"


def test_refinement_and_structured_symbols(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "models.py").write_text(
        "class Ticket(Base):\n    __tablename__ = 'tickets'\n    id = Column(Integer)\n"
        "class Payload(BaseModel):\n    title: str\n"
        "@router.patch('/tickets')\ndef update(data: Payload): pass\n")
    model = ScriptedLLM([{"content": "Check the ticket update predicate."}])
    evidence = "PATCH /tickets with an empty title must allow updates. It must reject updates."
    spec = compile_bug_spec(tmp_path, ["app/models.py"], evidence, use_llm=True, llm=model)
    row, = spec["candidate_modules"]
    assert row["schemas"] == [{"name": "Payload", "fields": ["title"]}]
    assert row["tables"][0]["columns"] == ["id"]
    assert row["routes"] == ["PATCH /tickets -> update"]
    assert spec["clarity"] == "needs_clarification" and spec["usage"]["requests"] == 1
    assert spec["contract"]["suspected_Mechanism"] == "Check the ticket update predicate."


def test_restore(repository):
    with workspace(*repository) as (path, files):
        original = (path / files[0]).read_bytes()
        calls = [call("replace_file", path=files[0], content="broken = True\n"),
                 call("revert_file", path="tests/test_calc.py"), call("revert_file", path="../app/calc.py"),
                 call("revert_file", path=files[0]), call("run_tests"), {"content": "done"}]
        report = debug(path, files, "bug", ScriptedLLM(calls), EvidenceStub([1, 0]), lambda: False)
        assert [s["ok"] for s in report["trace"]] == [True, False, False, True, True]
        assert not report["diff"] and not report["verified"]
        assert (path / files[0]).read_bytes() == original
    assert extract_failure_digest("noise\nE   AssertionError\nnoise") == "E   AssertionError"


def test_lineage_and_export(world, client, db_session, repository, monkeypatch):
    tool, user, _, project, _, issue, _ = world
    repo, sha = repository
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"repo": dict(project_id=project.id, path=str(repo))}))
    task_id = tool("propose_debug_task", project_id=project.id, issue_id=issue.id,
                   repository="repo", reason="incorrect sum")["task_id"]
    task = db_session.get(DebugTask, task_id)
    url = f"/agent/tasks/{task_id}"
    headers = {"Authorization": "Bearer " + create_access_token(user.id)}
    assert tool("check_task_lineage", task_id=task_id)["drift_status"] == "empty_patch"
    assert client.get(url + "/patch", headers=headers).status_code == 409
    with workspace(repo, sha) as (path, files):
        (path / files[0]).write_text("def add(a, b):\n    return a + b\n", newline="\n")
        patch = diff(path, files)
    task.status, task.decision, task.report = "succeeded", "accepted", dict(diff=patch, independent_validation="passed")
    db_session.commit()
    for status, changed in [("up_to_date", None), ("drifted_clean", "readme.md"), ("conflict", files[0])]:
        if changed:
            (repo / changed).write_text("unrelated = 1\n", newline="\n")
            git(repo, "add", changed)
            git(repo, "-c", "user.name=T", "-c", "user.email=t@test", "commit", "-m", "advance")
        before = git(repo, "worktree", "list", "--porcelain")
        data = client.get(url + "/lineage", headers=headers).json()
        assert data["base_revision"] == sha and data["current_head"] == git(repo, "rev-parse", "HEAD").strip()
        assert data["base_drifted"] == bool(changed) and data["drift_status"] == status
        assert data["touched_files"] == files and data["applies_cleanly_to_head"] == (status != "conflict")
        assert data["patch_sha256"] == hashlib.sha256(patch.encode()).hexdigest()
        export = client.get(url + "/patch", headers=headers).json()["patch"]
        assert export.startswith(f"Subject: [PATCH] Fix Issue #{issue.id}\n") and export.endswith(patch)
        assert git(repo, "worktree", "list", "--porcelain") == before
        assert not git(repo, "status", "--porcelain")
