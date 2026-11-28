import json
import sys
from types import SimpleNamespace

import pytest
from scripts import compare_models
from scripts.compare_models import aggregate, summarize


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


def test_aggregate_checks_fixture_within_each_case():
    rows = [dict(case=case, model=model, revision=case, image="image", test_hashes={"t": case},
                 total_tokens=5, usage_complete=True, passed=case == "one", seconds=2.5,
                 tools=["search_code", "edit_file", "edit_file"])
            for case in ("one", "two") for model in ("a", "b")]
    result = aggregate(rows)
    assert result["same_fixture"]
    assert result["models"]["a"] == {
        "passed_cases": 1, "total_cases": 2, "total_tokens": 10, "total_seconds": 5,
        "tools": {"search_code": 2, "edit_file": 4}, "search_code": 2, "edit_file": 4,
    }
    rows[-1].update(revision="different", usage_complete=False)
    result = aggregate(rows)
    assert not result["same_fixture"] and result["cases"]["one"]["same_fixture"]
    assert not result["cases"]["two"]["same_fixture"]
    assert result["models"]["b"]["total_tokens"] is None


@pytest.mark.parametrize("argv,expected", [
    (["model-a"], [("patch_null", "model-a")]),
    (["--cases", "patch_null", "status_transition", "model-a", "model-b"],
     [(case, model) for case in ("patch_null", "status_transition") for model in ("model-a", "model-b")]),
    (["model-a", "--cases", "all"], [(case, "model-a") for case in compare_models.CASES]),
])
def test_cli_dispatch_preserves_failed_trials(monkeypatch, capsys, argv, expected):
    dispatched = []

    def simulate(command, *, input, **kwargs):
        case = command[command.index("--case") + 1]
        dispatched.append((case, json.loads(input)["BUGFLOW_LLM_MODEL"]))
        return SimpleNamespace(stdout="{}", returncode=1)

    monkeypatch.setattr(sys, "argv", ["compare_models.py", *argv])
    monkeypatch.setattr(compare_models.subprocess, "run", simulate)
    assert compare_models.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert dispatched == expected
    assert [(r["case"], r["model"]) for r in result["trials"]] == expected
    assert not result["same_fixture"]
