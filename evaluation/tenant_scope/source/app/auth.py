from fastapi import HTTPException


def require_member(db, project_id, member):
    if not db.execute("SELECT 1 FROM members WHERE project_id=? AND member=?",
                      (project_id, member)).fetchone():
        raise HTTPException(404)
