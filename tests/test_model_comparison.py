import json
import pytest
from scripts.compare_models import summarize


@pytest.mark.parametrize("exit_code,independent,expected", [(0, 0, True), (1, 0, False), (0, 1, False)])
def test_verdict_requires_execution_evidence(exit_code, independent, expected):
    data = {"model": "fixture", "passed": True, "original_unchanged": True, "report": {
        "baseline": {"exit_code": 1}, "tests": [{"exit_code": 0}], "diff": "+change",
        "acceptance": {"result": {"exit_code": independent}, "tests_sha256": {"test": "hash"}}}}
    assert summarize("fixture", json.dumps(data), exit_code, 1)["passed"] is expected


def test_runner_failure_does_not_publish_child_output():
    row = summarize("fixture", "private diagnostic", 1, 2)
    assert row["stage"] == "runner_error" and not row["passed"]
    assert "private diagnostic" not in json.dumps(row)
