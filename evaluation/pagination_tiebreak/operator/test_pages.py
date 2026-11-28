def test_pages(service):
    client, _ = service
    for status, expected in (("open", [1, 2, 3, 4]), (None, [5, 1, 2, 3, 4]), ("closed", [5])):
        for offset in (0, 2, 4, 6):
            params = {"limit": 2, "offset": offset}
            if status is not None:
                params["status"] = status
            page = client.get("/issues", params=params).json()
            assert page["total"] == len(expected)
            assert [item["id"] for item in page["items"]] == expected[offset:offset + 2]
