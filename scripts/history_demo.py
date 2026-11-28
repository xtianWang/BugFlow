"""Exercise history retrieval on disposable data. Pass --live for a billable model query."""
import argparse
import os
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    os.environ["BUGFLOW_DATABASE_URL"] = "sqlite://"
    os.environ["BUGFLOW_SECRET_KEY"] = secrets.token_hex(32)
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool
    from app.database import Base, get_db
    from app.main import app

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = session
    try:
        with TestClient(app) as client:
            credentials = {"username": "history_demo", "password": secrets.token_urlsafe(24)}
            client.post("/auth/register", json=credentials).raise_for_status()
            login = client.post("/auth/login", json=credentials)
            login.raise_for_status()
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            project = client.post("/projects", headers=headers, json={"name": "演示项目"})
            project.raise_for_status()
            pid = project.json()["id"]
            def issue(title):
                response = client.post(f"/projects/{pid}/issues", headers=headers, json={"title": title})
                response.raise_for_status()
                return response.json()["id"]
            historical = issue("项目描述无法清空")
            current = issue("项目备注不能置空")
            response = client.get(f"/agent/projects/{pid}/related-issues", headers=headers,
                                  params={"issue_id": current, "q": "备注置空"})
            response.raise_for_status()
            assert response.json()[0]["issue_id"] == historical
            print("Retrieval matched historical Issue", historical)
            if args.live:
                result = client.post("/agent/chat", headers=headers, json={"project_id": pid,
                    "issue_id": current, "message": "之前有类似问题吗？查询项目历史，用中文引用具体 Issue 编号说明关联与证据限制。"})
                result.raise_for_status()
                data = result.json()
                assert historical in [source["issue_id"] for source in data["sources"]]
                assert not data["debug_task_ids"]
                print(data["answer"])
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


if __name__ == "__main__":
    main()
