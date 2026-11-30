"""Create the local BugFlow console demo. Stop the demo server before resetting it."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.agent.repositories import git, revision


FILES = {
    ".gitattributes": "* text eol=lf\n",
    "app/__init__.py": "",
    "app/orders.py": """def patch_order(order, changes):
    return {**order, **{key: value for key, value in changes.items() if value is not None}}
""",
    "app/pricing.py": """def discounted_total(cents, discount):
    return cents - discount
""",
    "app/pagination.py": """def page(items, offset, limit):
    return items[offset:offset + limit + 1]
""",
    "tests/test_orders.py": """from app.orders import patch_order


def test_omitted_note_is_preserved():
    assert patch_order({"note": "gift"}, {}) == {"note": "gift"}
""",
}


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


def create_repo(repo):
    repo.mkdir(parents=True, exist_ok=True)
    if any(repo.iterdir()):
        marker = repo / ".git/bugflow-demo-head"
        if not marker.is_file() or marker.read_text().strip() != revision(repo) or git(repo, "status", "--porcelain"):
            raise ValueError("Use an empty directory or a clean generated demo repository")
        return
    git(repo, "init", "-b", "main")
    for name, body in FILES.items():
        write(repo / name, body)
    git(repo, "add", "--", *FILES)
    git(repo, "-c", "user.name=BugFlow Demo", "-c", "user.email=owner@bugflow.dev",
        "commit", "-m", "Initial demo application")
    write(repo / ".git/bugflow-demo-head", revision(repo) + "\n")


def patch(name, old, new):
    from difflib import unified_diff
    original = FILES[name]
    return "".join(unified_diff(original.splitlines(True), original.replace(old, new).splitlines(True),
                                fromfile="a/" + name, tofile="b/" + name))


def populate(path, repo):
    from sqlalchemy import create_engine
    from app.agent.memory import prepare_memory
    from app.agent.service import propose_task
    from app.database import Base, configure_sqlite
    from app.models import Issue, IssueComment, Project, ProjectMember, User
    from app.security import hash_password

    engine = create_engine(URL.create("sqlite", database=str(path)))
    configure_sqlite(engine)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            owner, dev = [User(username=f"{role}@bugflow.dev", password_hash=hash_password("demo123456"))
                          for role in ("owner", "dev")]
            project = Project(name="BugFlow Demo Core", owner=owner)
            project.memberships.append(ProjectMember(user=dev))
            db.add(project)
            db.flush()
            os.environ["BUGFLOW_AGENT_REPOSITORIES"] = registry(project.id, repo)
            def issue(title, description, status="open"):
                row = Issue(project=project, creator=dev, title=title, description=description, status=status)
                db.add(row)
                return row

            issue("列表翻页偶尔丢数据", "Some items disappear on the next page.")
            orders = issue("PATCH /orders/{id} silently ignores explicit null",
                           'In app/orders.py, patch an order with {"note": null}. The response should clear note and preserve omitted fields.')
            orders.comments.append(IssueComment(author_id=owner.id, body="Reproduced with a gift note. An empty PATCH preserves it."))
            paging = issue("Adjacent pages repeat the boundary item",
                           "With offset 0 and limit 2, page() should return exactly two items.", "in_progress")
            pricing = issue("Discounts can produce a negative order total",
                            "When discount exceeds subtotal, discounted_total should return zero.")
            db.commit()
            page_diff = patch("app/pagination.py", "limit + 1", "limit")
            null_diff = patch("app/orders.py", "{key: value for key, value in changes.items() if value is not None}", "changes")

            def completed(row, reason, diff, decision=None, note=None):
                task = propose_task(db, dev, project.id, "core", reason, row.id)
                task.status, task.approver_id, task.decision = "succeeded", owner.id, decision
                task.report = dict(diff=diff, verified=True, validation="independent_tests_passed",
                                   independent_validation="passed", summary=reason, review_note=note,
                                   usage=dict(prompt_tokens=310, completion_tokens=86, total_tokens=396))
                db.add(prepare_memory(db, task, task.status, task.report, decision, note))
                db.commit()

            completed(paging, "Use an exclusive upper bound for page slices.", page_diff)
            completed(orders, "Merge supplied keys including explicit null.", null_diff, "accepted")
            completed(orders, "Discard the original order during partial updates.",
                      patch("app/orders.py", FILES["app/orders.py"].splitlines()[1], "    return changes.copy()"),
                      "rejected", "Dropping omitted keys loses existing order data.")
            propose_task(db, dev, project.id, "core", pricing.title, pricing.id)
            return project.id
    finally:
        engine.dispose()


def registry(project_id, repo):
    return json.dumps({"core": {"project_id": project_id, "path": str(repo), "default_branch": "main"}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "tmp/demo_bugflow.db")
    parser.add_argument("--repo", type=Path, default=ROOT / "tmp/demo_repo")
    parser.add_argument("--reset", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    db, repo = args.db.resolve(), args.repo.resolve()
    if db.name.lower().startswith("bugflow.db") or repo in (db, *db.parents) or db in repo.parents:
        parser.error("Choose separate demo database and repository paths")
    marker = db.with_name(db.name + ".demo-seed")
    if marker.is_symlink() or marker == repo or marker in repo.parents:
        parser.error("Invalid demo marker path")
    if db.exists() and (not marker.is_file() or marker.read_text(encoding="utf-8") != str(repo)):
        parser.error("Existing database does not belong to this demo")
    if any(Path(str(db) + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        parser.error("Close the demo database before seeding")
    create_repo(repo)
    db.parent.mkdir(parents=True, exist_ok=True)
    url = str(URL.create("sqlite", database=db.as_posix()))
    os.environ["BUGFLOW_DATABASE_URL"] = url
    os.environ.setdefault("BUGFLOW_SECRET_KEY", secrets.token_urlsafe(32))
    os.environ["BUGFLOW_EMBEDDING_MODEL"] = ""
    project_id = 1
    if args.reset or not db.exists():
        with TemporaryDirectory(dir=db.parent) as tmp:
            staged = Path(tmp) / "seed.sqlite"
            project_id = populate(staged, repo)
            staged.replace(db)
            staged_marker = Path(tmp) / "marker"
            write(staged_marker, str(repo))
            staged_marker.replace(marker)
    def quote(value):
        return "'" + value.replace("'", "''") + "'"
    print(f"project_id={project_id} | owner@bugflow.dev / dev@bugflow.dev | password: demo123456")
    print(f"Set-Location -LiteralPath {quote(str(ROOT))}; $env:BUGFLOW_DATABASE_URL={quote(url)}; "
          f"$env:BUGFLOW_AGENT_REPOSITORIES={quote(registry(project_id, repo))}; "
          "$env:BUGFLOW_SECRET_KEY=[guid]::NewGuid().ToString('N'); "
          f"& {quote(sys.executable)} -m uvicorn app.main:app")


if __name__ == "__main__":
    main()
