"""One-shot consumer; run periodically to recover expired executions and claim work."""
import time
from sqlalchemy.orm import Session
from app.database import engine
from app.models import User
from app.permissions import get_project_or_404, require_project_owner
from app.agent.models import DebugTask
from app.agent.repositories import binding
from app.agent.workspace import workspace
from app.agent.sandbox import Sandbox, ExecutionTimeout, Cancelled
from app.agent.llm import LLM, ModelError, Usage
from app.agent.memory import context, prepare_memory, retrieve_repair_memories
from app.agent.debug import debug
from app.agent.triage import compile_bug_spec
from app.agent.history import related
from app.agent.lifecycle import claim, checkpoint, recover_expired
from app.agent.acceptance import run_acceptance


def run_one(factory=lambda: Session(engine), llm=None, sandbox=None):
    recover_expired(factory)
    ownership = claim(factory)
    if ownership is None:
        return None
    task_id, token = ownership
    deadline = time.monotonic() + 300
    report = {"usage": Usage().summary(), "baseline": None, "tests": [], "trace": [], "diff": "", "verified": False,
              "validation": "not_evaluated", "independent_validation": "not_run"}

    def guard():
        checkpoint(factory, task_id, token)
        if time.monotonic() >= deadline:
            raise ExecutionTimeout("Execution time budget exceeded")
        return False

    def save():
        checkpoint(factory, task_id, token, report)

    previous_guard = None
    try:
        guard()
        with factory() as db:
            task = db.get(DebugTask, task_id)
            owner = db.get(User, task.approver_id)
            if owner is None or not owner.is_active:
                raise RuntimeError("Approver no longer active")
            require_project_owner(get_project_or_404(db, task.project_id), owner)
            repo = binding(task.project_id, task.repository)
            issue_id, evidence = context(db, task)
            memories = retrieve_repair_memories(db, task.project_id, evidence, embeddings=False)
            neighbors = related(db, owner, task.project_id, evidence, issue_id, embeddings=False)
            revision, reason = task.revision, task.reason
            project_id, repository = task.project_id, task.repository
        sandbox = sandbox or Sandbox()
        llm = llm or LLM()
        if isinstance(llm, LLM):
            previous_guard = llm.execution_guard, llm.execution_deadline
            llm.execution_guard = guard
            llm.execution_deadline = deadline
        sandbox.check()
        guard()
        with workspace(repo, revision) as (path, files):
            spec = compile_bug_spec(path, files, evidence, related=neighbors, memories=memories)
            report["bug_spec"] = spec
            debug(path, files, reason, llm, sandbox, guard,
                  spec=spec, memories=memories, report=report, persist=save, deadline=deadline)
            if report["verified"]:
                guard()
                acceptance = run_acceptance(project_id, repository, path, files, sandbox, guard)
                report["independent_validation"] = acceptance["status"]
                report["acceptance"] = acceptance
                if acceptance["status"] == "failed":
                    report["verified"] = False
                    report["validation"] = "independent_tests_failed"
                elif acceptance["status"] == "passed":
                    report["validation"] = "independent_tests_passed"
                save()
        guard()
        status = "succeeded" if report["verified"] else "failed"
    except Cancelled:
        status = "cancelled"
        report["error"] = "Cancelled"
    except ExecutionTimeout:
        status = "timed_out"
        report["error"] = "Execution time budget exceeded"
    except ModelError as error:
        status = "failed"
        report["error"] = error.code
    except Exception as error:
        status = "failed"
        report["error"] = type(error).__name__
        report["message"] = "Execution failed; check operator configuration"
    finally:
        if previous_guard is not None:
            llm.execution_guard, llm.execution_deadline = previous_guard
    try:
        with factory() as db:
            task = db.get(DebugTask, task_id)
            memory = prepare_memory(db, task, status, report) if task is not None else None
        checkpoint(factory, task_id, token, report, status, memory=memory)
    except Cancelled:
        pass  # A cancelled/recovered task cannot be overwritten by an old worker.
    return task_id


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover", action="store_true", help="Fail expired tasks without claiming work")
    args = parser.parse_args()
    print(recover_expired(lambda: Session(engine)) if args.recover else run_one() or "No queued task")
