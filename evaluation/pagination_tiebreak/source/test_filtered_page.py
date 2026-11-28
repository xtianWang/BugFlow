def test_filtered_page(service):
    client, _ = service
    result = client.get("/issues?status=open&limit=2").json()
    assert result == {"items": [{"id": 1}, {"id": 2}], "total": 4}
