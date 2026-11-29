"""Transactional extraction and project-scoped episodic retrieval."""

import json
import re
from app.agent.embeddings import provider_id, vectors

from sqlalchemy import select

from app.models import Issue, IssueComment
from app.agent.models import IssueTaskLink, RepairMemory
from app.agent.rag import rank, symbols


def context(db, task):
    issue = db.scalar(
        select(Issue)
        .join(IssueTaskLink, IssueTaskLink.issue_id == Issue.id)
        .where(
            IssueTaskLink.task_id == task.id,
            IssueTaskLink.issue_created_at == Issue.created_at,
            Issue.project_id == task.project_id,
        )
    )
    if issue is None:
        return None, task.reason
    comments = db.scalars(
        select(IssueComment.body)
        .where(IssueComment.issue_id == issue.id, ~IssueComment.body.startswith("[Triage Clarification]"))
        .order_by(IssueComment.id.desc())
        .limit(5)
    )
    return issue.id, "\n".join(
        [task.reason, issue.title, issue.description or "", *comments]
    )


def prepare_memory(db, task, status, report, decision=None, note=None):
    if decision:
        trust = "owner_" + decision
    elif status == "failed" and report.get("validation") == "independent_tests_failed":
        trust = "independent_failed"
    elif status == "succeeded" and report.get("verified") is True:
        trust = (
            "independent_verified"
            if report.get("independent_validation") == "passed"
            else "candidate_verified"
        )
    else:
        return
    negative = trust in {"independent_failed", "owner_rejected"}
    issue_id, symptom = context(db, task)
    diff = report.get("diff", "")
    files = list(dict.fromkeys(re.findall(r"^\+\+\+ b/([^\t\r\n]+)", diff, re.M)))[:15]
    summary = report.get("summary") or ""
    explanation = {
        "independent_failed": "Passed public tests but failed independent acceptance invariants.",
        "owner_rejected": "Owner rejected this patch. Avoid repeating this approach.",
    }.get(trust, "Verified fix.")
    lesson = f"{explanation} {note or ''}\nSymptom: {symptom[:180]}\nFiles: {', '.join(files)[:160]}\nApproach: {summary}"[
        :1200
    ]
    encoded = vectors([lesson])
    return RepairMemory(
        task_id=task.id,
        project_id=task.project_id,
        issue_id=issue_id,
        polarity="negative" if negative else "positive",
        trust_level=trust,
        touched_files=files,
        symbols=sorted(symbols(symptom + "\n" + diff + "\n" + summary))[:40],
        lesson=lesson,
        embedding=encoded[0] if encoded else None,
        embedding_provider=provider_id() if encoded else None,
    )


def search(db, project_id, query=None, polarity=None, limit=20, *, embeddings=True):
    stmt = select(RepairMemory).where(RepairMemory.project_id == project_id)
    if polarity:
        stmt = stmt.where(RepairMemory.polarity == polarity)
    stmt = stmt.order_by(RepairMemory.created_at.desc(), RepairMemory.task_id)
    rows = {m.task_id: m for m in db.scalars(stmt if query else stmt.limit(limit))}
    stored = {
        k: m.embedding
        for k, m in rows.items()
        if m.embedding and m.embedding_provider == provider_id()
    }
    ranked = (
        rank(
            query,
            {
                k: [(m.lesson, 2), (" ".join(m.symbols + m.touched_files), 1)]
                for k, m in rows.items()
            },
            stored=stored, embeddings=embeddings,
        )
        if query
        else [(k, {}) for k in rows]
    )
    return [
        {
            name: getattr(rows[k], name)
            for name in (
                "task_id",
                "issue_id",
                "polarity",
                "trust_level",
                "lesson",
                "symbols",
                "touched_files",
            )
        }
        | info
        for k, info in ranked[:limit]
    ]


def retrieve_repair_memories(db, project_id, query, touched_hints=None, limit=4, *, embeddings=True):
    hints = [touched_hints] if isinstance(touched_hints, str) else (touched_hints or [])
    query = " ".join([query, *hints]).strip()
    if not query or limit <= 0:
        return []
    found = []
    counts = {"positive": 0, "negative": 0}
    for item in search(db, project_id, query, limit=None, embeddings=embeddings):
        polarity = item["polarity"]
        if counts[polarity] < 2:
            counts[polarity] += 1
            found.append(item)
            if len(found) == min(limit, 4):
                break
    cards = []
    for m in found:
        card = {k: m[k] for k in ("task_id", "polarity", "trust_level")}
        card["lesson"] = m["lesson"][
            : max(
                0,
                1590 // min(limit, len(found))
                - len(json.dumps(card, ensure_ascii=False))
                - 20,
            )
        ]
        cards.append(card)
    while cards and len(json.dumps(cards, ensure_ascii=False)) > 1600:
        longest = max(cards, key=lambda c: len(c["lesson"]))
        longest["lesson"] = longest["lesson"][:-8]
    return cards
