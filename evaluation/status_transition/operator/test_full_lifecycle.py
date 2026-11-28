def test_full_lifecycle(service):
    client, db = service
    for status in ("in_progress", "resolved", "closed"):
        response = client.patch("/issues/1", json={"status": status})
        assert response.status_code == 200
        assert response.json()["status"] == status
        for invalid in (status, "open"):
            assert client.patch("/issues/1", json={"status": invalid}).status_code in (400, 409)
            assert db.execute("SELECT status FROM issues WHERE id=1").fetchone() == (status,)
