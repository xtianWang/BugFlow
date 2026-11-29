"""Compact terminal reports and optionally reclaim SQLite storage."""
import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import models  # register core foreign-key targets
from app.agent.models import AgentTrace, DebugTask
from app.database import engine


def prune(target_engine, days=30, vacuum=False, dry_run=False, prune_traces=False):
    if days < 1:
        raise ValueError("days must be positive")
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    terminal = ("succeeded", "failed", "cancelled", "timed_out", "rejected", "finished")
    tasks = select(DebugTask).where(DebugTask.created_at < cutoff, DebugTask.status.in_(terminal))
    compacted = traces = 0
    with Session(target_engine) as db, db.begin():
        for task in db.scalars(tasks.execution_options(yield_per=1)):
            report = dict(task.report or {})
            if report.get("compacted"):
                continue
            for run in [report.get("baseline"), *report.get("tests", [])]:
                if isinstance(run, dict):
                    run.pop("output", None)
            if isinstance(report.get("bug_spec"), dict):
                report["bug_spec"] = {k: report["bug_spec"].get(k) for k in ("clarity", "contract")}
            if "diff" in report:
                report["diff"] = report["diff"][:4000]
            if not dry_run:
                task.report = dict(report, compacted=True)
                db.flush()
            compacted += 1
        if prune_traces:
            terminal_traces = AgentTrace.status.in_(("succeeded", "failed"))
            if dry_run:
                traces = db.scalar(select(func.count()).select_from(AgentTrace).where(terminal_traces))
            else:
                traces = db.execute(delete(AgentTrace).where(terminal_traces)).rowcount
    if vacuum and not dry_run:
        with target_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM")
    return compacted, traces


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    for flag in ("--vacuum", "--dry-run", "--prune-traces"):
        parser.add_argument(flag, action="store_true")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    counts = prune(engine, **vars(args))
    print(f"dry_run={args.dry_run} reports={counts[0]} traces={counts[1]}")
