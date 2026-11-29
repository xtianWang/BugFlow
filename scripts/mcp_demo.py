"""Run a member's offline MCP session against a disposable BugFlow project."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def demo(directory):
    os.environ.update(BUGFLOW_DATABASE_URL="sqlite:///" + (directory / "demo.db").as_posix(),
                      BUGFLOW_SECRET_KEY=secrets.token_hex(32))
    from fastapi.testclient import TestClient
    from app.database import Base, engine
    from app.main import app

    repo = directory / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull,
                                        "-c", "commit.gpgSign=false", *args]).decode().strip()
    git("init", "-q")
    git("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
        "commit", "--allow-empty", "-qm", "demo revision")
    Base.metadata.create_all(engine)
    try:
        with TestClient(app) as client:
            def post(url, payload, token=None):
                headers = {"Authorization": "Bearer " + token} if token else {}
                response = client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                return response.json()

            def register(name):
                credentials = dict(username=name, password=secrets.token_urlsafe(20))
                post("/auth/register", credentials)
                return post("/auth/login", credentials)["access_token"]

            owner, member = register("owner"), register("member")
            pid = post("/projects", {"name": "History"}, owner)["id"]
            private = post("/projects", {"name": "Private"}, owner)["id"]
            post(f"/projects/{pid}/members", {"username": "member"}, owner)
            def issue(project, title):
                return post(f"/projects/{project}/issues", {"title": title}, owner)["id"]
            old, current = issue(pid, "描述清空"), issue(pid, "备注置空")
            hidden = issue(private, "描述清空")
            env = dict(os.environ, BUGFLOW_MCP_TOKEN=member, BUGFLOW_MCP_PROJECT_ID="",
                       BUGFLOW_AGENT_REPOSITORIES=json.dumps({"demo": {"project_id": pid, "path": str(repo)}}))
            def request(i, method, **params):
                return dict(jsonrpc="2.0", id=i, method=method, params=params)
            messages = [
                request(1, "initialize", protocolVersion="2025-03-26", capabilities={},
                        clientInfo=dict(name="demo", version="1")),
                dict(jsonrpc="2.0", method="notifications/initialized"),
                request(2, "tools/list"),
                request(3, "tools/call", name="find_related_issues",
                        arguments=dict(project_id=pid, query="备注置空", exclude_issue_id=current)),
                request(4, "tools/call", name="propose_debug_task",
                        arguments=dict(project_id=pid, issue_id=current, repository="demo", reason="Inspect history")),
                request(5, "tools/call", name="get_issue", arguments=dict(project_id=private, issue_id=hidden)),
            ]
            with subprocess.Popen([sys.executable, "-B", "-m", "app.agent.mcp_server"], cwd=ROOT,
                                  env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
                try:
                    output, _ = process.communicate(b"".join(
                        (json.dumps(m, ensure_ascii=False) + "\n").encode() for m in messages), timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise
            assert process.returncode == 0
            replies = [json.loads(line) for line in output.splitlines()]
            assert [r["id"] for r in replies] == [1, 2, 3, 4, 5]
            init, catalog, search, proposal, denied = [r["result"] for r in replies]
            assert init["protocolVersion"] == "2025-03-26" and len(catalog["tools"]) == 9
            assert not search["isError"] and not proposal["isError"] and denied["isError"]
            hit, = json.loads(search["content"][0]["text"])
            task = json.loads(proposal["content"][0]["text"])
            assert hit["issue_id"] == old and hit["matched_terms"]
            stored = client.get("/agent/tasks/" + task["task_id"], headers={"Authorization": "Bearer " + owner}).json()
            assert stored["status"] == task["status"] == "awaiting_authorization"
            assert stored["approver_id"] is None and stored["revision"] == git("rev-parse", "HEAD")
            return dict(tools=len(catalog["tools"]), historical_issue=old, matched_terms=hit["matched_terms"],
                        status=stored["status"], cross_project_denied=denied["isError"])
    finally:
        engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(demo(Path(folder))))
