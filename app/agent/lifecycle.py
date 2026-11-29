"""Single-host leases. Expiry fails closed; never automatically replay code execution."""
import copy
import time
from uuid import uuid4

from sqlalchemy import exists, select, update

from app.agent.models import DebugTask, DebugLease
from app.agent.sandbox import Cancelled

LEASE_SECONDS = 180


def recover_expired(factory, now=None):
    now = time.time() if now is None else now
    alive = exists().where(DebugLease.task_id == DebugTask.id, DebugLease.expires_at > now)
    with factory() as db:
        tasks = list(db.scalars(select(DebugTask).where(DebugTask.status == "running", ~alive)))
        count = 0
        for task in tasks:
            report = dict(task.report)
            report["error"] = "WorkerLeaseExpired"
            changed = db.execute(update(DebugTask).where(DebugTask.id == task.id,
                DebugTask.status == "running", ~alive).values(status="failed", report=report))
            count += changed.rowcount
        db.commit()
        return count


def claim(factory, now=None):
    now = time.time() if now is None else now
    with factory() as db:
        task_id = db.scalar(select(DebugTask.id).where(DebugTask.status == "queued")
                            .order_by(DebugTask.created_at))
        if task_id is None:
            return None
        token = str(uuid4())
        changed = db.execute(update(DebugTask).where(
            DebugTask.id == task_id, DebugTask.status == "queued").values(status="running"))
        if changed.rowcount != 1:
            db.rollback()
            return None
        db.add(DebugLease(task_id=task_id, token=token, expires_at=now + LEASE_SECONDS))
        db.commit()
        return task_id, token


def checkpoint(factory, task_id, token, report=None, status=None, now=None, *, memory=None):
    now = time.time() if now is None else now
    alive = exists().where(DebugLease.task_id == task_id, DebugLease.token == token,
                           DebugLease.expires_at > now)
    values = {} if report is None else {"report": copy.deepcopy(report)}
    if status is not None:
        values["status"] = status
    # The task update serializes checkpoints with cancellation and expiry recovery.
    if not values:
        values["status"] = "running"
    with factory() as db:
        changed = db.execute(update(DebugTask).where(
            DebugTask.id == task_id, DebugTask.status == "running", alive).values(**values))
        if changed.rowcount != 1:
            db.rollback()
            raise Cancelled("Execution ownership lost")
        if memory is not None:
            db.merge(memory)
        db.execute(update(DebugLease).where(DebugLease.task_id == task_id,
            DebugLease.token == token).values(expires_at=now + LEASE_SECONDS))
        db.commit()
