"""Run one PATCH trial per named model at a single configured provider."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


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
               revision=result.get("revision"), image=result.get("image"),
               baseline=(evidence.get("baseline") or {}).get("exit_code"),
               candidate=[test["exit_code"] for test in evidence.get("tests", [])],
               acceptance=independent.get("result", {}).get("exit_code"),
               test_hashes=independent.get("tests_sha256"),
               tools=[event["tool"] for event in evidence.get("trace", [])],
               original_unchanged=result.get("original_unchanged"),
               patch_lines=len(evidence.get("diff", "").splitlines()))
    usage = result.get("usage", evidence.get("usage", {}))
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
                         and row["acceptance"] == 0 and row["test_hashes"] and row["patch_lines"])
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+")
    parser.add_argument("--config-stdin", action="store_true")
    args = parser.parse_args()
    if not 1 <= len(args.models) <= 4 or len(set(args.models)) != len(args.models):
        parser.error("Specify one to four distinct model IDs")
    config = json.loads(sys.stdin.readline()) if args.config_stdin else {}
    rows = []
    for model in args.models:
        config["BUGFLOW_LLM_MODEL"] = model
        started = time.monotonic()
        run = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("live_acceptance.py")),
                              "--patch-null", "--config-stdin"], input=json.dumps(config),
                             text=True, capture_output=True, env=os.environ.copy())
        rows.append(summarize(model, run.stdout, run.returncode, time.monotonic() - started))
    identities = {(r["revision"], r["image"], json.dumps(r["test_hashes"], sort_keys=True)) for r in rows}
    comparable = len(identities) == 1 and all(r["revision"] and r["image"] and r["test_hashes"] for r in rows)
    print(json.dumps({"case": "patch_null", "same_fixture": comparable, "trials": rows}, indent=2))
    return 0 if comparable and all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
