import json

import httpx
from sqlalchemy.orm import Session

from app.agent import embeddings, rag
from app.agent.memory import retrieve_repair_memories
from app.agent.models import DebugTask, RepairMemory
from app.agent.worker import run_one
from conftest import test_engine
from evaluation.retrieval_eval import QUERIES, run, seed
from app.agent.history import related
from test_agent import ScriptedLLM, call, context, identity
from test_agent_execution import EvidenceStub, repository


def test_worker_and_owner(
    client, db_session, context, identity, repository, monkeypatch
):
    owner, headers, project = context
    pid = project["id"]
    repo, sha = repository
    monkeypatch.setenv(
        "BUGFLOW_AGENT_REPOSITORIES",
        json.dumps({"fixture": {"project_id": pid, "path": str(repo)}}),
    )
    monkeypatch.setenv("BUGFLOW_EMBEDDING_MODEL", "")
    ids = []
    for acceptance in ("failed", "passed", "passed"):
        task = DebugTask(
            project_id=pid,
            requester_id=owner["id"],
            approver_id=owner["id"],
            repository="fixture",
            revision=sha,
            reason="addition arithmetic",
            status="queued",
        )
        db_session.add(task)
        db_session.commit()
        monkeypatch.setattr(
            "app.agent.worker.run_acceptance", lambda *args: {"status": acceptance}
        )
        llm = ScriptedLLM(
            [
                call(
                    "replace_file",
                    path="app/calc.py",
                    content="def add(a,b): return a+b\n",
                ),
                call("run_tests"),
                {"content": "Repair addition operator."},
            ]
        )
        run_one(lambda: Session(test_engine), llm=llm, sandbox=EvidenceStub([1, 0]))
        db_session.refresh(task)
        card = db_session.get(RepairMemory, task.id)
        assert card.touched_files == ["app/calc.py"]
        assert card.trust_level == (
            "independent_failed" if acceptance == "failed" else "independent_verified"
        )
        assert set(task.report["memories_used"]) == set(ids)
        if len(ids) == 2:
            message = next(
                m["content"]
                for m in llm.messages
                if "Project repair memory" in (m.get("content") or "")
            )
            assert all(
                key in message
                for key in [*ids, "POSITIVE VERIFIED FIXES", "NEGATIVE ANTI-PATTERNS"]
            )
        ids.append(task.id)
    for key, decision in zip(ids[1:], ("accepted", "rejected")):
        response = client.post(
            f"/agent/tasks/{key}/review",
            headers=headers,
            json={"decision": decision, "review_note": "Check omitted fields"},
        )
        assert response.status_code == 200
        db_session.expire_all()
        card = db_session.get(RepairMemory, key)
        assert (
            card.trust_level == "owner_" + decision
            and "Check omitted fields" in card.lesson
        )
        assert card.polarity == ("positive" if decision == "accepted" else "negative")
    cards = retrieve_repair_memories(db_session, pid, "arithmetic")
    assert len(cards) == 3 and len(json.dumps(cards, ensure_ascii=False)) <= 1600
    url = f"/agent/projects/{pid}/memories"
    assert (
        len(client.get(url, headers=headers, params={"polarity": "negative"}).json())
        == 2
    )
    _, other = identity("memory_outsider")
    assert client.get(url, headers=other).status_code == 403


def test_embedding_rrf(monkeypatch):
    monkeypatch.setenv("BUGFLOW_EMBEDDING_MODEL", "mock")
    monkeypatch.setenv("BUGFLOW_LLM_BASE_URL", "https://local.invalid/v1")
    monkeypatch.setenv("BUGFLOW_LLM_API_KEY", "fixture")
    requests = []

    def respond(request):
        requests.append(request.url.path)
        texts = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [0, 1] if t == "unrelated" else [1, 0]}
                    for i, t in enumerate(texts)
                ]
            },
        )

    monkeypatch.setattr(
        rag, "vectors", lambda ts: embeddings.vectors(ts, httpx.MockTransport(respond))
    )
    docs = {
        1: [("PATCH exclude_unset", 1)],
        2: [("unrelated", 1)],
        3: [("preserve omitted fields", 1)],
    }
    first, semantic = rag.rank("PATCH exclude_unset", docs)
    assert first[0] == 1 and first[1]["channels"] == ["bm25", "symbol", "embedding"]
    assert first[1]["matched_symbols"] == ["PATCH", "exclude_unset"]
    assert semantic[0] == 3 and semantic[1]["channels"] == ["embedding"]
    assert requests == ["/v1/embeddings"]
    monkeypatch.setenv("BUGFLOW_EMBEDDING_MODEL", "")
    assert rag.rank("unfindable", docs) == [] and len(requests) == 1


def test_comment_evidence_and_project_memory(db_session, monkeypatch):
    monkeypatch.setenv("BUGFLOW_EMBEDDING_MODEL", "")
    user = seed(db_session)
    hit = related(db_session, user, 1, "stable_order_by app/paging.py")[0]
    assert hit["issue_id"] == 2 and hit["comments_matched"]
    assert hit["channels"] == ["bm25", "symbol"] and hit["score"] > 0
    assert "app/paging.py" in hit["matched_symbols"]
    assert related(db_session, user, 1, "quasar_private_marker") == []
    first = retrieve_repair_memories(db_session, 1, "blanket_reset")
    second = retrieve_repair_memories(db_session, 2, "blanket_reset")
    assert len(first) == len(second) == 1
    assert first[0]["task_id"] != second[0]["task_id"]


def test_quantitative_ablation():
    assert len(QUERIES) == 16
    results = run()
    hybrid = results["v30_hybrid_rag"]
    assert hybrid["abstentions"] == 2
    assert all(row["CrossProjectLeakRate"] == 0 for row in results.values())
    for metric in ("MRR", "Hit@1"):
        assert hybrid[metric] > max(
            results[m][metric] for m in ("lexical_only", "v23_synonym")
        )
