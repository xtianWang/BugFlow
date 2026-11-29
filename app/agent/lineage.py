"""Check the recorded patch against a pinned HEAD in an isolated snapshot."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from app.agent.repositories import binding, git, revision, RepositoryError
from app.agent.workspace import workspace


def check_patch_lineage(task, db):
    repo = binding(task.project_id, task.repository)
    head = revision(repo)
    patch = (task.report or {}).get("diff", "")
    raw = patch.encode("utf-8")
    drifted = head != task.revision
    clean, touched = False, []
    status = "empty_patch"
    if raw.strip():
        status = "conflict"
        with TemporaryDirectory() as tmp, workspace(repo, head) as (path, files):
            patchfile = Path(tmp) / "candidate.patch"
            patchfile.write_bytes(raw)
            try:
                stats = git(path, "apply", "--numstat", "-z", str(patchfile))
                touched = [entry.split("\t", 2)[2] for entry in stats.split("\0") if entry]
                if touched and all(n in files and n.startswith("app/") and n.endswith(".py") for n in touched):
                    git(path, "apply", "--check", str(patchfile))
                    clean = True
                    status = "drifted_clean" if drifted else "up_to_date"
            except RepositoryError:
                pass
    return dict(base_revision=task.revision, current_head=head, base_drifted=drifted,
                drift_status=status, applies_cleanly_to_head=clean,
                patch_sha256=hashlib.sha256(raw).hexdigest(), touched_files=touched)
