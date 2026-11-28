def test_clear_description(project):
    client, db = project
    response = client.patch("/projects/1", json={"description": None})
    assert response.status_code == 200
    assert response.json() == {"name": "before", "description": None}
    assert db.execute("SELECT description FROM project").fetchone() == (None,)
