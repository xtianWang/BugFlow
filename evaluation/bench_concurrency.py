"""Offline HTTP contention benchmark. Run as a standalone Python process."""
import os
import secrets
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter

from fastapi.testclient import TestClient

WORKERS = 30


def burst(name, request, expected):
    gate = Barrier(WORKERS + 1)

    def worker(index):
        gate.wait(timeout=30)
        start = perf_counter()
        response = request(index)
        return response.status_code, (perf_counter() - start) * 1000

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(worker, i) for i in range(WORKERS)]
        start = perf_counter()
        gate.wait(timeout=30)
        results = [future.result() for future in futures]
        wall = (perf_counter() - start) * 1000
    counts = Counter(code for code, _ in results)
    ms = sorted(duration for _, duration in results)
    if counts != expected:
        raise RuntimeError(f"{name}: unexpected responses {counts}")
    print(f"{name} statuses={dict(sorted(counts.items()))} wall_ms={wall:.3f} "
          f"p50_ms={ms[14]:.3f} p95_ms={ms[28]:.3f}")


def run(directory):
    path = Path(directory, "bench.sqlite").resolve()
    os.environ["BUGFLOW_DATABASE_URL"] = f"sqlite:///{path.as_posix()}"
    os.environ["BUGFLOW_SECRET_KEY"] = secrets.token_hex(32)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.database import Base, engine
    from app.main import app

    if Path(engine.url.database).resolve() != path:
        raise RuntimeError("Application engine must target the temporary database")
    try:
        Base.metadata.create_all(engine)
        with engine.connect() as connection:
            for pragma, value in [("journal_mode", "wal"), ("busy_timeout", 5000)]:
                if connection.exec_driver_sql(f"PRAGMA {pragma}").scalar_one() != value:
                    raise RuntimeError(f"Unexpected {pragma}")
        with TestClient(app) as client:
            credentials = {"username": "benchmark", "password": secrets.token_hex(16)}
            client.post("/auth/register", json=credentials).raise_for_status()
            token = client.post("/auth/login", json=credentials).raise_for_status().json()["access_token"]
            client.headers["Authorization"] = f"Bearer {token}"
            project = client.post("/projects", json={"name": "Benchmark"}).raise_for_status().json()
            listing = f"/projects/{project['id']}/issues"
            issue = client.post(listing, json={"title": "Contention"}).raise_for_status().json()
            url = f"/issues/{issue['id']}"
            comments = url + "/comments"

            def transition(_):
                return client.patch(url + "/status", json={"expected_status": "open", "status": "in_progress"})

            def mix(index):
                if index % 2:
                    return client.post(comments, json={"body": str(index)})
                response = client.get(listing, params={"limit": 1, "offset": 0})
                if response.is_success and [row["id"] for row in response.json()] != [issue["id"]]:
                    raise RuntimeError("Incorrect page contents")
                return response

            burst("transition", transition, {200: 1, 409: 29})
            burst("mixed", mix, {200: 15, 201: 15})
            rows = client.get(comments).raise_for_status().json()
            if sorted(row["body"] for row in rows) != sorted(str(i) for i in range(1, WORKERS, 2)):
                raise RuntimeError("Incorrect persisted comments")
            if client.get(url).raise_for_status().json()["status"] != "in_progress":
                raise RuntimeError("Incorrect final issue status")
    finally:
        engine.dispose()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        run(directory)
