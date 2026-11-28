def list_issues(db, status, limit, offset):
    where = " WHERE status = ?" if status is not None else ""
    params = (status,) if status is not None else ()
    total = db.execute("SELECT COUNT(*) FROM issues").fetchone()[0]
    rows = db.execute(
        "SELECT id FROM issues" + where + " ORDER BY priority_rank DESC, id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return {"items": [{"id": row[0]} for row in rows], "total": total}
