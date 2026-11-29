"""BugFlow's newline-delimited JSON-RPC tool server. Run with python -m app.agent.mcp_server."""
import json
import os
import sys
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agent.memory import retrieve_repair_memories
from app.agent.history import authorize, related
from app.agent.repositories import RepositoryError
from app.agent.service import issue_data, propose_task
from app.database import engine
from app.dependencies import get_current_user
from app.models import Project, ProjectMember
from app.routers.agent import debug_history, get_task, lineage, triage_issue, Triage

Sessions = sessionmaker(engine)
ProjectId = Annotated[int, Field(gt=0, le=2**63 - 1)]


class Empty(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class InProject(Empty):
    project_id: ProjectId


class Issue(InProject):
    issue_id: ProjectId


class TriageArgs(Issue, Triage):
    pass


class MemorySearch(InProject):
    query: str = Field(min_length=1, max_length=200)


class Search(MemorySearch):
    exclude_issue_id: ProjectId | None = None


class History(Issue):
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


class Task(Empty):
    task_id: str = Field(min_length=1)


class Proposal(InProject):
    repository: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=2000)
    issue_id: ProjectId | None = None


TOOLS = {
    "triage_issue": (TriageArgs, "Compile an issue specification against a bound repository."),
    "check_task_lineage": (Task, "Check patch applicability at the current repository HEAD."),
    "list_projects": (Empty, "List accessible projects and your role."),
    "get_issue": (Issue, "Read an issue in its project."),
    "search_repair_memory": (MemorySearch, "Search project repair lessons and anti-patterns."),
    "find_related_issues": (Search, "Find similar issues, matched terms and historical reports."),
    "get_issue_debug_history": (History, "Read up to 50 linked tasks in timeline order."),
    "get_debug_task": (Task, "Read a debug task and its report."),
    "propose_debug_task": (Proposal, "Propose a debug task for human owner approval."),
}


def project_scope():
    value = os.getenv("BUGFLOW_MCP_PROJECT_ID")
    if not value:
        return None
    digits = value.lstrip("0")
    if not value.isascii() or not value.isdecimal() or not 1 <= len(digits) <= 19 or int(digits) >= 2**63:
        raise HTTPException(403, "Invalid configured project scope")
    return int(digits)


def check_scope(scope, project_id):
    if scope is not None and project_id != scope:
        raise HTTPException(403, "Outside configured project scope")


def execute(name, args, db, user, scope):
    if name == "list_projects":
        stmt = select(Project).where((Project.owner_id == user.id) |
                                     Project.memberships.any(ProjectMember.user_id == user.id))
        if scope is not None:
            stmt = stmt.where(Project.id == scope)
        return [dict(id=p.id, name=p.name, description=p.description,
                     role="owner" if p.owner_id == user.id else "member")
                for p in db.scalars(stmt.order_by(Project.id))]
    if name in {"get_debug_task", "check_task_lineage"}:
        task = get_task(args.task_id, db, user)
        check_scope(scope, task["project_id"])
        return lineage(args.task_id, db, user) if name == "check_task_lineage" else task
    check_scope(scope, args.project_id)
    if name == "triage_issue":
        from app.agent.llm import LLM
        return triage_issue(args.project_id, args.issue_id, args, db, user, LLM())
    if name == "get_issue":
        return issue_data(authorize(db, user, args.project_id, args.issue_id), db)
    if name == "search_repair_memory":
        authorize(db, user, args.project_id)
        return retrieve_repair_memories(db, args.project_id, args.query)
    if name == "find_related_issues":
        return related(db, user, args.project_id, args.query, args.exclude_issue_id)
    if name == "get_issue_debug_history":
        return debug_history(args.project_id, args.issue_id, args.offset, db, user)
    if name == "propose_debug_task":
        task = propose_task(db, user, args.project_id, args.repository, args.reason, args.issue_id)
        return dict(task_id=task.id, status=task.status, revision=task.revision)
    raise KeyError(name)


def call_tool(name, arguments, session_factory):
    try:
        with session_factory() as db:
            user = get_current_user(os.getenv("BUGFLOW_MCP_TOKEN", ""), db)
            args = TOOLS[name][0].model_validate(arguments)
            data = execute(name, args, db, user, project_scope())
        failed = False
    except (HTTPException, RepositoryError, ValidationError) as exc:
        message = exc.detail if isinstance(exc, HTTPException) else (
            "Invalid tool arguments" if isinstance(exc, ValidationError) else "Repository unavailable")
        data, failed = {"error": message}, True
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
            "isError": failed}


def error(code, message, request_id=None):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def dispatch(msg, session_factory):
    if (not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0"
            or not isinstance(msg.get("method"), str)
            or ("id" in msg and type(msg["id"]) not in (str, int))):
        return error(-32600, "Invalid Request")
    if "id" not in msg:
        return None if isinstance(msg.get("params", {}), (dict, list)) else error(-32600, "Invalid Request")
    method, params, rid = msg["method"], msg.get("params", {}), msg["id"]
    if not isinstance(params, dict):
        return error(-32602, "Invalid params", rid)
    if method == "initialize":
        version = params.get("protocolVersion")
        if not (isinstance(version, str) and isinstance(params.get("capabilities"), dict)
                and isinstance(params.get("clientInfo"), dict)
                and all(isinstance(params["clientInfo"].get(k), str) for k in ("name", "version"))):
            return error(-32602, "Invalid params", rid)
        result = {"protocolVersion": version if version == "2025-03-26" else "2024-11-05",
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "bugflow-mcp", "version": "3.1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [dict(name=name, description=desc, inputSchema=model.model_json_schema())
                            for name, (model, desc) in TOOLS.items()]}
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
            return error(-32602, "Invalid params", rid)
        try:
            result = call_tool(name, args, session_factory)
        except Exception:
            return error(-32603, "Internal error", rid)
    else:
        return error(-32601, "Method not found", rid)
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def invalid_constant(value):
    raise ValueError("Invalid JSON number")


def handle_message(raw_line, session_factory=Sessions):
    try:
        msg = json.loads(raw_line, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return error(-32700, "Parse error")
    if isinstance(msg, list) and msg:
        return [reply for item in msg if (reply := dispatch(item, session_factory)) is not None] or None
    return dispatch(msg, session_factory)


def serve_stdio():
    if not os.getenv("BUGFLOW_DATABASE_URL"):
        raise SystemExit("Set BUGFLOW_DATABASE_URL before starting the MCP server")
    for line in sys.stdin.buffer:
        reply = handle_message(line)
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    serve_stdio()
