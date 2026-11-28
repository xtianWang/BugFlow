from app.agent.history import related
from app.agent.models import DebugTask, IssueTaskLink
from app.models import Issue, User
from test_agent import call, context, identity, model
from test_agent_execution import repository
import json
import pytest


def issue(client, project_id, headers, title):
    response = client.post(f"/projects/{project_id}/issues", headers=headers, json={"title": title})
    assert response.status_code == 201
    return response.json()["id"]


def test_context_link_and_report_search(client, context, model, repository, monkeypatch, db_session):
    _, headers, project = context
    pid = project["id"]
    source = issue(client, pid, headers, "历史工单")
    current = issue(client, pid, headers, "当前工单")
    monkeypatch.setenv("BUGFLOW_AGENT_REPOSITORIES", json.dumps({"fixture": {"project_id": pid, "path": str(repository[0])}}))
    model(call("request_debug", reason="investigate", repository="fixture"), {"content": "pending"})
    response = client.post("/agent/chat", headers=headers, json={"project_id": pid, "issue_id": source, "message": "debug"})
    task_id, = response.json()["debug_task_ids"]
    history = f"/agent/projects/{pid}/issues/{source}/debug-history"
    assert client.get(history, headers=headers).json()[0]["status"] == "awaiting_authorization"
    task = db_session.get(DebugTask, task_id)
    task.report = {"summary": "描述清空问题", "independent_validation": "passed"}
    task.status, task.decision = "succeeded", "accepted"
    db_session.commit()
    model(call("find_related_issues", query="备注置空"), {"content": "see history"})
    response = client.post("/agent/chat", headers=headers, json={"project_id": pid, "issue_id": current, "message": "类似问题"})
    hit, = response.json()["sources"]
    assert hit["issue_id"] == source
    report, = hit["reports"]
    assert (report["decision"], report["independent_validation"]) == ("accepted", "passed")
    assert client.get(report["url"], headers=headers).json()["id"] == task_id
    assert client.get(hit["url"], headers=headers).status_code == 200
    assert client.delete(hit["url"], headers=headers).status_code == 200
    assert client.get(history, headers=headers).status_code == 404


def test_unlinked_legacy_task_and_reused_issue_id(client, context, db_session):
    from datetime import timedelta
    owner, headers, project = context
    pid = project["id"]
    id_ = issue(client, pid, headers, "current issue")
    task = DebugTask(project_id=pid, requester_id=owner["id"], repository="fixture",
                     revision="a"*40, reason="legacy", report={"summary":"old confidential evidence"})
    db_session.add(task)
    db_session.commit()
    url = f"/agent/projects/{pid}/issues/{id_}/debug-history"
    assert client.get(url, headers=headers).json() == []
    previous = db_session.get(Issue, id_).created_at - timedelta(days=1)
    db_session.add(IssueTaskLink(task_id=task.id, issue_id=id_, issue_created_at=previous))
    db_session.commit()
    assert client.get(url, headers=headers).json() == []
    assert client.get(f"/agent/projects/{pid}/related-issues", headers=headers,
                      params={"q":"confidential"}).json() == []


def test_foreign_issue_exclusion(client, context, identity, model):
    _, headers, p = context
    _, other = identity("other_owner")
    pid = p["id"]
    foreign = client.post("/projects", headers=other, json={"name":"foreign"}).json()["id"]
    hidden = issue(client, foreign, other, "描述清空问题")
    url = f"/agent/projects/{pid}/related-issues"
    assert client.get(url, headers=headers, params={"q":"描述"}).json() == []
    assert client.get(url, headers=other, params={"q":"描述"}).status_code == 403
    assert client.get(url, params={"q":"描述"}).status_code == 401
    assert client.get(f"/agent/projects/{pid}/issues/{hidden}/debug-history", headers=headers).status_code == 404
    assert client.post("/agent/chat", headers=headers, json={"project_id":pid, "issue_id":hidden, "message":"debug"}).status_code == 404


@pytest.mark.parametrize("title,query", [("描述清空", "备注置空"), ("登录过期", "登陆失效"),
                                       ("重复申请", "duplicate"), ("容量不足", "名额")])
def test_synonym_recall_vs_literal(client, context, db_session, title, query):
    owner, headers, project = context
    pid = project["id"]
    historical = issue(client, pid, headers, title)
    issue(client, pid, headers, "界面颜色异常")
    user = db_session.get(User, owner["id"])
    assert related(db_session, user, pid, query, expand=False) == []
    assert related(db_session, user, pid, query)[0]["issue_id"] == historical
    assert related(db_session, user, pid, "发票邮寄") == []
    assert related(db_session, user, pid, query, historical) == []
