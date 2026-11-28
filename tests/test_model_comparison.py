import json
import pytest
from scripts.compare_models import summarize


@pytest.mark.parametrize("exit_code,independent,expected", [(0, 0, True), (1, 0, False), (0, 1, False)])
def test_verdict_requires_execution_evidence(exit_code, independent, expected):
    data = {"model": "fixture", "passed": True, "original_unchanged": True, "report": {
        "baseline": {"exit_code": 1}, "tests": [{"exit_code": 0}], "diff": "+change",
        "acceptance": {"result": {"exit_code": independent}, "tests_sha256": {"test": "hash"}}}}
    assert summarize("fixture", json.dumps(data), exit_code, 1)["passed"] is expected
    for invalid in (-1, True, "3"):
        data["report"]["usage"] = {"requests": invalid}
        assert not summarize("fixture", json.dumps(data), exit_code, 1)["passed"]


def test_runner_failure_does_not_publish_child_output():
    row = summarize("fixture", "private diagnostic", 1, 2)
    assert row["stage"] == "runner_error" and not row["passed"]
    assert "private diagnostic" not in json.dumps(row)


def test_usage_columns_prefer_whole_trial():
    usage = {"requests": 3, "prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
    row = summarize("fixture", json.dumps({"usage": usage, "report": {"usage": {"requests": 1}}}), 1, 0)
    assert {k: row[k] for k in usage} == usage
