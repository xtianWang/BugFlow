def test_rename(service):
    client, db = service
    response = client.patch("/projects/1/issues/1", headers={"X-Member": "alice"},
                            json={"title": "renamed"})
    assert response.status_code == 200
    assert db.execute("SELECT title FROM issues WHERE id=1").fetchone() == ("renamed",)
