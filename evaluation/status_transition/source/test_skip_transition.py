def test_skip_transition(service):
    client, db = service
    assert client.patch("/issues/1", json={"status": "closed"}).status_code in (400, 409)
    assert db.execute("SELECT status FROM issues WHERE id=1").fetchone() == ("open",)
