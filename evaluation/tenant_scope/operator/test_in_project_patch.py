def test_scoped_update(service):
    client, db = service
    def rename(project, issue):
        return client.patch(f"/projects/{project}/issues/{issue}", headers={"X-Member": "bob"},
                            json={"title": "edited"}).status_code

    assert rename(2, 2) == 200
    assert rename(1, 1) == 404
    assert rename(2, 1) == 404
    assert db.execute("SELECT title FROM issues ORDER BY id").fetchall() == [("first",), ("edited",)]
