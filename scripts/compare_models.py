"""Run benchmark cases per named model at a single configured provider."""
from collections import Counter
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluation.cases import CASES


def summarize(model, output, exit_code, seconds):
    row = {"model": model, "seconds": round(seconds, 2), "passed": False}
    try:
        result = json.loads(output)
    except ValueError:
        result = {}
    if not isinstance(result, dict):
        result = {}
    evidence = result.get("report", {})
    independent = evidence.get("acceptance", {})
    row.update(stage=result.get("stage", result.get("status", "runner_error")),
               error=evidence.get("error"),
               revision=result.get("revision"), image=result.get("image"),
               baseline=(evidence.get("baseline") or {}).get("exit_code"),
               candidate=[test["exit_code"] for test in evidence.get("tests", [])],
               acceptance=independent.get("result", {}).get("exit_code"),
               test_hashes=independent.get("tests_sha256"),
               fixture_test_hashes=result.get("fixture_test_hashes"),
               tools=[event["tool"] for event in evidence.get("trace", [])],
               original_unchanged=result.get("original_unchanged"),
               patch_lines=len(evidence.get("diff", "").splitlines()))
    usage = result.get("usage", evidence.get("usage", {}))
    row["usage_complete"] = isinstance(usage, dict) and usage.get("usage_complete") is True
    valid_usage = isinstance(usage, dict)
    for key in ("requests", "prompt_tokens", "completion_tokens", "total_tokens"):
        present = isinstance(usage, dict) and key in usage
        value = usage[key] if present else None
        valid = type(value) is int and value >= 0
        valid_usage &= not present or valid
        row[key] = value if valid else None
    row["passed"] = bool(valid_usage and exit_code == 0 and result.get("passed") is True
                         and result.get("model") == model and row["original_unchanged"]
                         and row["baseline"] == 1 and row["candidate"][-1:] == [0]
                         and row["acceptance"] == 0 and row["test_hashes"] and row["patch_lines"]
                         and row["fixture_test_hashes"] in (None, row["test_hashes"]))
    return row


def aggregate(rows):
    cases = {}
    for name in dict.fromkeys(row["case"] for row in rows):
        trials = [r for r in rows if r["case"] == name]
        identities = [(r["revision"], r["image"], r.get("fixture_test_hashes") or r["test_hashes"])
                      for r in trials]
        same = all(all(identity) and identity == identities[0] for identity in identities)
        cases[name] = {"same_fixture": same, "trials": trials}
    models = {}
    for model in dict.fromkeys(row["model"] for row in rows):
        trials = [r for r in rows if r["model"] == model]
        tools = Counter(tool for r in trials for tool in r["tools"])
        models[model] = {
            "passed_cases": sum(r["passed"] for r in trials), "total_cases": len(trials),
            "total_tokens": sum(r["total_tokens"] for r in trials)
            if all(r["total_tokens"] is not None and r["usage_complete"] for r in trials) else None,
            "total_seconds": round(sum(r["seconds"] for r in trials), 2),
            "tools": dict(tools), "search_code": tools["search_code"], "edit_file": tools["edit_file"],
        }
    return {"case": next(iter(cases)) if len(cases) == 1 else "multiple", "cases": cases,
            "same_fixture": all(case["same_fixture"] for case in cases.values()),
            "models": models, "trials": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+")
    parser.add_argument("--config-stdin", action="store_true")
    parser.add_argument("--cases", nargs="+", default=["patch_null"])
    # Allow case names followed immediately by positional model IDs.
    argv = sys.argv[1:]
    if "--cases" in argv:
        pos = argv.index("--cases") + 1
        while pos < len(argv) and argv[pos] in (*CASES, "all"):
            pos += 1
        if pos < len(argv) and not argv[pos].startswith("-"):
            argv = argv[pos:] + argv[:pos]
    args = parser.parse_args(argv)
    selected = list(CASES) if args.cases == ["all"] else args.cases
    if len(set(selected)) != len(selected) or any(name not in CASES for name in selected):
        parser.error("Specify distinct benchmark cases or all")
    if not 1 <= len(args.models) <= 4 or len(set(args.models)) != len(args.models):
        parser.error("Specify one to four distinct model IDs")
    config = json.loads(sys.stdin.readline()) if args.config_stdin else {}
    rows = []
    for name in selected:
        for model in args.models:
            config["BUGFLOW_LLM_MODEL"] = model
            started = time.monotonic()
            run = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("live_acceptance.py")),
                                  "--case", name, "--config-stdin"], input=json.dumps(config),
                                 text=True, capture_output=True, env=os.environ.copy())
            row = summarize(model, run.stdout, run.returncode, time.monotonic() - started)
            rows.append(dict(row, case=name))
    result = aggregate(rows)
    print(json.dumps(result, indent=2))
    return 0 if result["same_fixture"] and all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
