"""Operator-owned tests, executed only in the same approved sandbox after the model finishes."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from app.agent.repositories import RepositoryError


def run_acceptance(project_id, repository, path, files, sandbox, cancelled):
    try:
        item = json.loads(os.getenv("BUGFLOW_AGENT_REPOSITORIES", "{}"))[repository]
        if item["project_id"] != project_id:
            raise ValueError()
        configured = item.get("acceptance_tests")
        if configured is None:
            return {"status": "not_run"}
        root = Path(configured).resolve(strict=True)
        if not root.is_dir():
            raise ValueError()
        tests = sorted(root.glob("test_*.py"))
        if not tests or len(tests) > 20:
            raise ValueError()
        payloads = {}
        for test in tests:
            if test.is_symlink() or not test.is_file() or test.stat().st_size > 100_000:
                raise ValueError()
            payloads[test.name] = test.read_bytes()
    except (KeyError, TypeError, ValueError, OSError):
        raise RepositoryError("Invalid operator acceptance test configuration") from None
    with tempfile.TemporaryDirectory(prefix="bugflow-acceptance-") as temp:
        snapshot = Path(temp)
        for name in files:
            target = snapshot / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((path / name).read_bytes())
        directory = snapshot / "bugflow_operator_acceptance"
        if directory.exists():
            raise RepositoryError("Reserved acceptance path exists in repository")
        directory.mkdir()
        extra = []
        for name, data in payloads.items():
            (directory / name).write_bytes(data)
            extra.append("bugflow_operator_acceptance/" + name)
        result = sandbox.run(snapshot, [*files, *extra], cancelled)
        return {"status": "passed" if result["exit_code"] == 0 else "failed",
                "tests_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()},
                "result": result}
