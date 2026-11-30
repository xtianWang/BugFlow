# V3.2 offline benchmark report

Windows NT 10.0.26200.0 · Intel Core i7-13700H · CPython 3.14.6. Single local observations. Ranking inputs and expected HTTP outcomes are fixed. Timings depend on scheduling and machine load.

## Reproduce from the repository root (PowerShell)

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:BUGFLOW_DATABASE_URL = 'sqlite://'
.\.venv\Scripts\python -B scripts/eval_retrieval.py
.\.venv\Scripts\python -B evaluation/bench_concurrency.py
.\.venv\Scripts\python -B -m pytest -q -rs -p no:cacheprovider
node --check app/static/app.js
```

## Deterministic offline retrieval

`evaluation/retrieval_eval.py` seeds an in-memory corpus and disables remote embeddings. Hit@1, Recall@3 and MRR use 14 answerable queries. Leakage uses all 16 queries. Abstentions count empty results on the two unanswerable queries.

| Mode | Hit@1 | Recall@3 | MRR | CrossProjectLeakRate | abstentions | avg_ms |
|---|---:|---:|---:|---:|---:|---:|
| lexical_only | 0.07142857142857142 | 0.07142857142857142 | 0.07142857142857142 | 0.0 | 2 | 0.4091312498530897 |
| v23_synonym | 0.2857142857142857 | 0.2857142857142857 | 0.2857142857142857 | 0.0 | 2 | 0.5242937502316636 |
| v30_hybrid_rag | 1.0 | 1.0 | 1.0 | 0.0 | 2 | 4.0702499998133135 |

## Offline HTTP concurrency

One burst per workload, 30 synchronized client threads, authenticated in-process FastAPI TestClient, application connection pool, temporary file database. The script checks WAL and a 5000 ms busy timeout. Wall time starts when the coordinator enters the barrier and ends when all responses arrive. Latency measures each client operation after barrier release, including client-side validation for reads. Percentiles use nearest rank. Setup and final persistence checks are outside the timer.

| Workload | HTTP outcomes | Wall ms | p50 ms | p95 ms | HTTP 500 | SQLite lock failures |
|---|---|---:|---:|---:|---:|---:|
| Same issue, expected open → in_progress | 1 × 200, 29 × 409 | 87.574 | 74.661 | 84.498 | 0 | 0 |
| 15 paginated reads + 15 comment creates | 15 × 200, 15 × 201 | 155.486 | 98.417 | 133.505 | 0 | 0 |

Unhandled database errors propagate through TestClient and fail the run. Final checks read back the winning state and all 15 unique comment bodies.

## Offline regression checks

Windows pytest: **210 passed, 2 skipped, 1 warning in 58.53s**. Skips require POSIX executable bits or symlink creation. FastAPI TestClient emitted a Starlette httpx deprecation warning. Node syntax check exited 0.

## Live LLM and runsc

No live runs in this pass. The four directories registered in `evaluation/cases.py` contain candidate source and operator test fixtures. Pytest validates their manifests and compiles baseline, correct and naive variants. Container calibration and model-driven repairs require separate runs. Historical evidence is in [the four-case evaluation](benchmark-v2.6.md) and [the V3.1 spec and lineage record](spec-lineage-v3.1.md).
