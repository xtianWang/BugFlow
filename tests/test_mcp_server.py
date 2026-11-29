import json
from datetime import timedelta
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy.orm import sessionmaker

from app.agent.mcp_server import handle_message
from app.agent.models import DebugTask, IssueTaskLink
from app.models import Issue, Project, ProjectMember, User
from app.security import create_access_token
from test_agent_execution import repository


def rpc(method, params=None, **kwargs):
    return handle_message(json.dumps(dict(jsonrpc="2.0", method=method, params=params or {}, id="r")), **kwargs)


@pytest.mark.parametrize("version,chosen", [("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"),
                                            ("future", "2024-11-05")])
def test_handshake(version, chosen):
    assert rpc("initialize", dict(protocolVersion=version, capabilities={}, clientInfo=dict(name="test", version="1"))) == {
        "id": "r", "jsonrpc": "2.0", "result": {"capabilities": {"tools": {}}, "protocolVersion": chosen,
                                               "serverInfo": {"name": "bugflow-mcp", "version": "3.1.0"}}}
    assert handle_message('{"jsonrpc":"2.0","method":"notifications/initialized"}') is None
    assert rpc("ping")["result"] == {}


@pytest.mark.parametrize("raw,code", [("{", -32700), ("{}", -32600), ("[]", -32600),
                                      ('{"method":"ping","id":1}', -32600),
                                      ('{"jsonrpc":"2.0","method":"ping","id":true}', -32600)])
def test_invalid_message(raw, code):
    reply = handle_message(raw)
    assert reply["id"] is None and reply["error"]["code"] == code


def test_catalog_and_errors():
    tools = rpc("tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == {"search_repair_memory", "list_projects", "get_issue", "find_related_issues",
        "get_issue_debug_history", "get_debug_task", "propose_debug_task", "check_task_lineage", "triage_issue"}
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
    assert rpc("other")["error"]["code"] == -32601
    for params in ({"name": "approve"}, {"name": []}, {"name": "get_issue", "arguments": None}):
        assert rpc("tools/call", params)["error"]["code"] == -32602


@pytest.fixture
def world(db_session, monkeypatch):
    db = db_session
    user, other = (User(username=name, password_hash="unused") for name in ("member", "other"))
    db.add_all([user, other])
    db.flush()
    owned, shared, private = (Project(name=n, owner_id=i) for n, i in [
        ("owned", user.id), ("shared", other.id), ("private", other.id)])
    db.add_all([owned, shared, private])
    db.flush()
    db.add(ProjectMember(project_id=shared.id, user_id=user.id))
    old, hidden = (Issue(title="描述清空", project_id=p.id, creator_id=other.id) for p in (shared, private))
    db.add_all([old, hidden])
    db.commit()
    monkeypatch.setenv("BUGFLOW_MCP_TOKEN", create_access_token(user.id))
    monkeypatch.delenv("BUGFLOW_MCP_PROJECT_ID", raising=False)
    factory = sessionmaker(db.get_bind())
    def tool(name, *, fails=False, **args):
        result = rpc("tools/call", dict(name=name, arguments=args), session_factory=factory)["result"]
        assert result["isError"] is fails
        return json.loads(result["content"][0]["text"])
    return tool, user, owned, shared, private, old, hidden


def test_revocation_and_scope(world, db_session, monkeypatch):
    tool, user, owned, shared, private, old, hidden = world
    assert [(p["id"], p["role"]) for p in tool("list_projects")] == [(owned.id, "owner"), (shared.id, "member")]
    tool("get_issue", project_id=private.id, issue_id=hidden.id, fails=True)
    tool("get_issue", project_id=shared.id, issue_id=hidden.id, fails=True)
    for value in (" ", "0", "-1", "+1", "1.0", "１２", "9"*100):
        monkeypatch.setenv("BUGFLOW_MCP_PROJECT_ID", value)
        tool("list_projects", fails=True)
    monkeypatch.setenv("BUGFLOW_MCP_PROJECT_ID", str(owned.id))
    assert [p["id"] for p in tool("list_projects")] == [owned.id]
    tool("get_issue", project_id=shared.id, issue_id=old.id, fails=True)
    user.is_active = False
    db_session.commit()
    tool("list_projects", fails=True)
    user.is_active = True
    db_session.commit()
    monkeypatch.delenv("BUGFLOW_MCP_TOKEN")
    tool("list_projects", fails=True)
    monkeypatch.setenv("BUGFLOW_MCP_TOKEN", "sensitive-invalid-token")
    assert "sensitive" not in str(tool("list_projects", fails=True))


def test_tasks_history_and_retrieval(world, repository, db_session, monkeypatch):
    tool, user, owned, shared, private, old, hidden = world
    path, revision = repository
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"repo": dict(project_id=shared.id, path=str(path))}))
    args = dict(project_id=shared.id, issue_id=old.id)
    assert tool("get_issue", **args)["title"] == old.title
    for bad in (dict(user_id=user.id), dict(token="secret"), dict(project_id=str(shared.id)), dict(issue_id=True)):
        tool("get_issue", **(args | bad), fails=True)
    for bad in (dict(repository="unknown"), dict(issue_id=hidden.id)):
        tool("propose_debug_task", **(args | dict(repository="repo", reason="debug") | bad), fails=True)
    assert db_session.query(DebugTask).count() == 0
    proposal = tool("propose_debug_task", **args, repository="repo", reason="debug")
    task_id = proposal["task_id"]
    task = db_session.get(DebugTask, task_id)
    assert task.status == proposal["status"] == "awaiting_authorization"
    assert task.approver_id is None and task.requester_id == user.id and task.revision == revision
    link = db_session.get(IssueTaskLink, task_id)
    assert link.issue_id == old.id and link.issue_created_at == old.created_at
    task.report = dict(validation="passed", independent_validation="passed", summary="historical report",
                       usage={"total_tokens": 12}, diff="example")
    db_session.commit()
    assert tool("get_debug_task", task_id=task_id)["report"] == task.report
    hit, = tool("find_related_issues", project_id=shared.id, query="备注置空")
    assert hit["issue_id"] == old.id and "描述" in hit["matched_terms"]
    report, = hit["reports"]
    assert report["summary"] == task.report["summary"] and report["independent_validation"] == "passed"
    assert tool("find_related_issues", project_id=shared.id, query="备注", exclude_issue_id=old.id) == []
    row, = tool("get_issue_debug_history", **args)
    assert row["task_id"] == task_id and tool("get_issue_debug_history", **args, offset=1) == []
    link.issue_created_at -= timedelta(days=1)
    db_session.commit()
    assert tool("get_issue_debug_history", **args) == []
    monkeypatch.setenv("BUGFLOW_MCP_PROJECT_ID", str(owned.id))
    tool("get_debug_task", task_id=task_id, fails=True)
    monkeypatch.delenv("BUGFLOW_MCP_PROJECT_ID")
    db_session.delete(db_session.get(ProjectMember, (shared.id, user.id)))
    db_session.commit()
    tool("get_debug_task", task_id=task_id, fails=True)


def test_real_stdio_demo():
    script = Path(__file__).resolve().parents[1] / "scripts" / "mcp_demo.py"
    run = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, timeout=60)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result["status"] == "awaiting_authorization" and result["cross_project_denied"]
