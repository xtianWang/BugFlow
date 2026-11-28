def test_name_only_preserves_description(project):
    client, db = project
    response = client.patch("/projects/1", json={"name": "after"})
    assert response.status_code == 200
    assert response.json() == {"name": "after", "description": "keep me"}
    assert db.execute("SELECT name, description FROM project").fetchone() == ("after", "keep me")
