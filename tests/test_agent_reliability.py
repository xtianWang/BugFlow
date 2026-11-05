import copy
import pytest
from sqlalchemy.orm import Session
from conftest import test_engine
from app.models import User, Project
from app.agent.models import DebugTask
from app.agent.lifecycle import claim, checkpoint, recover_expired, LEASE_SECONDS
from app.agent.sandbox import Cancelled, ExecutionTimeout
from app.agent.debug import debug
from app.agent.workspace import workspace
from app.agent.llm import ModelError
from test_agent import ScriptedLLM, call
from test_agent_execution import repository, EvidenceStub


@pytest.fixture
def queued(db_session):
    user = User(username="lease_owner", password_hash="unused")
    db_session.add(user)
    db_session.flush()
    project = Project(name="lease", owner_id=user.id)
    db_session.add(project)
    db_session.flush()
    task = DebugTask(project_id=project.id, requester_id=user.id, approver_id=user.id,
                     repository="fixture", revision="a" * 40, reason="bug", status="queued")
    db_session.add(task)
    db_session.commit()
    return task.id


def factory():
    return Session(test_engine)


def test_expired_worker_cannot_revive_or_overwrite_evidence(queued):
    task_id, token = claim(factory, now=100)
    assert claim(factory, now=100) is None
    checkpoint(factory, task_id, token, {"baseline": {"exit_code": 1}}, now=101)
    assert recover_expired(factory, now=101 + LEASE_SECONDS) == 1
    with pytest.raises(Cancelled):
        checkpoint(factory, task_id, token, {"lost": True}, "succeeded", now=102 + LEASE_SECONDS)
    with factory() as db:
        task = db.get(DebugTask, task_id)
        assert task.status == "failed"
        assert task.report == {"baseline": {"exit_code": 1}, "error": "WorkerLeaseExpired"}
    assert recover_expired(factory, now=1000) == 0


def test_live_lease_and_cancel_fence(queued):
    task_id, token = claim(factory, now=100)
    assert recover_expired(factory, now=101) == 0
    with pytest.raises(Cancelled):
        checkpoint(factory, task_id, "wrong-token", now=101)
    with factory() as db:
        db.get(DebugTask, task_id).status = "cancelled"
        db.commit()
    with pytest.raises(Cancelled):
        checkpoint(factory, task_id, token, {"wrong": True}, "succeeded", now=101)
    with factory() as db:
        assert db.get(DebugTask, task_id).status == "cancelled"


@pytest.mark.parametrize("arguments", [{"path": None}, {"path": 1}, {"path": []},
                                       {"path": "app/calc.py", "extra": True}])
def test_bad_tool_arguments_are_feedback(repository, arguments):
    repo, sha = repository
    with workspace(repo, sha) as (path, files):
        model = ScriptedLLM([call("read_file", **arguments), {"content": "cannot fix"}])
        result = debug(path, files, "bug", model, EvidenceStub([1]), lambda: False)
        assert result["trace"][0]["error"] == "invalid_arguments"
        assert not result["verified"]


def test_partial_evidence_survives_model_failure(repository):
    repo, sha = repository
    saved = []
    report = {"baseline": None, "tests": [], "trace": [], "diff": "", "verified": False}
    class Model:
        calls = 0
        def complete(self, *args):
            self.calls += 1
            if self.calls == 1:
                return call("replace_file", path="app/calc.py", content="def add(a,b): return a+b\n")
            raise ModelError()
    with workspace(repo, sha) as (path, files):
        with pytest.raises(ModelError):
            debug(path, files, "bug", Model(), EvidenceStub([1]), lambda: False,
                  report=report, persist=lambda: saved.append(copy.deepcopy(report)))
    assert saved[-1]["baseline"]["exit_code"] == 1
    assert saved[-1]["diff"]
    assert saved[-1]["trace"][0]["tool"] == "replace_file"


def test_budget_includes_baseline(repository, monkeypatch):
    repo, sha = repository
    clock = [0]
    monkeypatch.setattr("app.agent.debug.time.monotonic", lambda: clock[0])
    class Slow(EvidenceStub):
        def run(self, *args):
            clock[0] = 301
            return {"exit_code": 1}
    with workspace(repo, sha) as (path, files):
        with pytest.raises(ExecutionTimeout):
            debug(path, files, "bug", ScriptedLLM([]), Slow([]), lambda: False)


def test_abrupt_worker_exit_is_recoverable(tmp_path):
    import os
    import subprocess
    import sys
    import time
    from sqlalchemy import create_engine
    from app.database import Base
    url = "sqlite:///" + (tmp_path / "crash.db").as_posix()
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    local_factory = lambda: Session(engine)
    with local_factory() as db:
        user = User(username="crash", password_hash="unused")
        db.add(user)
        db.flush()
        project = Project(name="crash", owner_id=user.id)
        db.add(project)
        db.flush()
        task = DebugTask(project_id=project.id, requester_id=user.id, repository="fixture",
                         revision="a" * 40, reason="test", status="queued")
        db.add(task)
        db.commit()
        task_id = task.id
    code = '''import os,sys
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.agent.lifecycle import claim, checkpoint
engine=create_engine(sys.argv[1])
factory=lambda: Session(engine)
task,token=claim(factory)
checkpoint(factory,task,token,{"baseline":{"exit_code":1}})
os._exit(17)
'''
    try:
        result = subprocess.run([sys.executable, "-B", "-c", code, url],
                                capture_output=True, timeout=20, env=os.environ.copy())
        assert result.returncode == 17
        assert recover_expired(local_factory, now=time.time() + LEASE_SECONDS + 1) == 1
        with local_factory() as db:
            task = db.get(DebugTask, task_id)
            assert task.status == "failed"
            assert task.report["baseline"]["exit_code"] == 1
            assert task.report["error"] == "WorkerLeaseExpired"
    finally:
        engine.dispose()


def test_llm_expired_budget_never_calls_provider(monkeypatch):
    from app.agent.llm import LLM, Settings
    model = LLM()
    model.execution_deadline = 0
    monkeypatch.setattr("app.agent.llm.httpx.Client", lambda **kwargs: pytest.fail("provider called"))
    with pytest.raises(ExecutionTimeout):
        model._request(Settings("test-only", "test", "https://example.invalid"), [], [], "auto")


@pytest.mark.parametrize("code,status", [(0, "passed"), (1, "failed"), (5, "failed")])
def test_operator_acceptance_is_separate_and_sandboxed(tmp_path, monkeypatch, code, status):
    import json
    from app.agent.acceptance import run_acceptance
    source = tmp_path / "source"
    source.mkdir()
    (source / "calc.py").write_text("value = 1\n")
    tests = tmp_path / "operator"
    tests.mkdir()
    content = "def test_expected(): assert True\n"
    (tests / "test_expected.py").write_text(content)
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"demo": {
        "project_id": 1, "acceptance_tests": str(tests)}}))
    class Sandbox:
        def run(self, path, files, cancelled):
            assert path != source
            assert "bugflow_operator_acceptance/test_expected.py" in files
            assert (path / "bugflow_operator_acceptance/test_expected.py").read_text() == content
            return {"exit_code": code, "output": "test double"}
    result = run_acceptance(1, "demo", source, ["calc.py"], Sandbox(), lambda: False)
    assert result["status"] == status
    assert len(result["tests_sha256"]["test_expected.py"]) == 64
    assert list(source.iterdir()) == [source / "calc.py"]


def test_configured_empty_acceptance_fails_closed(tmp_path, monkeypatch):
    import json
    from app.agent.acceptance import run_acceptance
    from app.agent.repositories import RepositoryError
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"demo": {
        "project_id": 1, "acceptance_tests": str(tmp_path)}}))
    with pytest.raises(RepositoryError):
        run_acceptance(1, "demo", tmp_path, [], None, lambda: False)


@pytest.mark.parametrize("acceptance,expected", [("failed", "failed"), ("passed", "succeeded"),
                                                ("not_run", "succeeded")])
def test_worker_honors_independent_verdict(queued, repository, monkeypatch, acceptance, expected):
    import json
    from app.agent.worker import run_one
    repo, sha = repository
    with factory() as db:
        task = db.get(DebugTask, queued)
        task.revision = sha
        project_id = task.project_id
        db.commit()
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"fixture": {
        "project_id": project_id, "path": str(repo)}}))
    monkeypatch.setattr("app.agent.worker.run_acceptance", lambda *args: {"status": acceptance})
    model = ScriptedLLM([call("replace_file", path="app/calc.py", content="def add(a,b): return a+b\n"),
                         call("run_tests"), {"content": "candidate"}])
    run_one(factory, model, EvidenceStub([1, 0]))
    with factory() as db:
        task = db.get(DebugTask, queued)
        assert task.status == expected
        assert task.report["independent_validation"] == acceptance
        assert task.report["verified"] is (acceptance != "failed")
        assert task.report["diff"] and task.report["baseline"]["exit_code"] == 1
