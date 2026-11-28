from fastapi import HTTPException


def update_title(db, project_id, issue_id, title):
    changed = db.execute(
        "UPDATE issues SET title=? WHERE project_id=? AND id=? AND title=?",
        (title, project_id, issue_id, title),
    )
    if not changed.rowcount:
        raise HTTPException(404)
    return {"id": issue_id, "title": title}
