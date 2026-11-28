"""Offline transport, model and sandbox fixtures only."""
import json

import httpx
import pytest

from app.agent.debug import debug, search_code
from app.agent.llm import LLM
from app.agent.models import DebugTask
from app.agent.worker import run_one
from app.agent.workspace import workspace
from test_agent import ScriptedLLM, call, context, identity
from test_agent_config import config, transport, probe_reply
from test_agent_execution import EvidenceStub, repository
from test_agent_reliability import factory, queued


def test_snapshot_search(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.py").write_text(("NeEdLe." + "x" * 201 + "\n") * 31)
    (tmp_path / "other.py").write_text("needle.")
    (tmp_path / "app/hidden.py").write_bytes(b"\xff")
    files = ["other.py", "app/a.py"]
    result = search_code(tmp_path, files, "needle.", "app/")
    assert result["truncated"]
    assert [m["line"] for m in result["matches"]] == list(range(1, 31))
    assert all(m["path"] == "app/a.py" and len(m["text"]) == 200 for m in result["matches"])
    assert search_code(tmp_path, files, "needle.*", None)["matches"] == []


def test_search_skips_symlink(tmp_path):
    target = tmp_path / "private.py"
    target.write_text("hidden")
    link = tmp_path / "link.py"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlink creation unavailable")
    assert not search_code(tmp_path, ["link.py"], "hidden", None)["matches"]


def test_surgical_repair(repository):
    with workspace(*repository) as (path, files):
        model = ScriptedLLM([call("edit_file", path="app/calc.py", old_text="a - b", new_text="a + b"),
                             call("run_tests"), {"content": "done"}])
        report = debug(path, files, "fix", model, EvidenceStub([1, 0]), lambda: False)
        assert report["verified"]
        assert report["diff"].splitlines()[-2:] == ["-    return a - b", "+    return a + b"]
        assert report["usage"]["requests"] == 3 and not report["usage"]["usage_complete"]


@pytest.mark.parametrize("name,old,new,error", [
    ("app/calc.py", "missing", "", "target text not found"),
    ("app/calc.py", "a", "", "ambiguous"),
    ("app/calc.py", "return", "return", "no-op edit"),
    ("test_calc.py", "return", "", "Tool rejected"),
    ("../x.py", "return", "", "Tool rejected"),
    ("app/calc.py", "return", "\u754c" * 40000, "size limit"),
], ids=["missing", "ambiguous", "no-op", "test", "traversal", "oversize"])
def test_rejected_edits(repository, name, old, new, error):
    with workspace(*repository) as (path, files):
        target = path / "app/calc.py"
        original = target.read_bytes()
        (path / "test_calc.py").write_bytes(original)
        model = ScriptedLLM([call("edit_file", path=name, old_text=old, new_text=new), {"content": "done"}])
        report = debug(path, files + ["test_calc.py"], "fix", model, EvidenceStub([1]), lambda: False)
        assert not report["trace"][0]["ok"] and not report["verified"]
        assert error in json.loads(model.messages[-1]["content"])["error"]
        assert target.read_bytes() == (path / "test_calc.py").read_bytes() == original


def metered(transport):
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        message = probe_reply().json()["choices"][0]["message"] if len(requests) == 1 else {"content": "done"}
        return httpx.Response(200, json={"choices": [{"message": message}],
                                         "usage": {"prompt_tokens": 50, "completion_tokens": 7}})
    transport(handler)
    return requests


@pytest.mark.parametrize("budget,status,requests", [("99", 503, 0), ("100", 502, 2), ("", 200, 2)])
def test_chat_meter(client, context, transport, config, monkeypatch, budget, status, requests):
    seen = metered(transport)
    monkeypatch.setenv("BUGFLOW_LLM_MAX_TOKENS_BUDGET", budget)
    _, headers, project = context
    response = client.post("/agent/chat", json={"project_id": project["id"], "message": "hello"}, headers=headers)
    assert response.status_code == status
    data = response.json()
    trace_id = data["trace_id"] if status == 200 else data["detail"]["trace_id"]
    event = client.get("/agent/traces/" + trace_id, headers=headers).json()["events"][-1]
    usage = event["usage"]
    assert len(seen) == usage["requests"] == requests
    assert usage["total_tokens"] == requests * 57
    assert usage["probe_requests"] == int(bool(requests))
    if status == 200:
        assert data["usage"] == usage and usage["usage_complete"]
    else:
        assert event["error_code"] == ("llm_invalid_config" if status == 503 else "llm_token_budget_exceeded")


def test_worker_budget(queued, repository, monkeypatch, config, transport):
    repo, sha = repository
    with factory() as db:
        task = db.get(DebugTask, queued)
        task.revision = sha
        monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"fixture": {
            "project_id": task.project_id, "path": str(repo)}}))
        db.commit()
    monkeypatch.setenv("BUGFLOW_LLM_MAX_TOKENS_BUDGET", "100")
    def handler(request):
        assert json.loads(request.content)["tool_choice"] == "required"
        return httpx.Response(200, json=probe_reply().json() | {"usage": {"total_tokens": 101}})
    transport(handler)
    run_one(factory, LLM(), EvidenceStub([1]))
    with factory() as db:
        task = db.get(DebugTask, queued)
        assert task.status == "failed" and task.report["error"] == "llm_token_budget_exceeded"
        assert task.report["usage"]["total_tokens"] == 101
        assert task.report["usage"]["requests"] == 1
