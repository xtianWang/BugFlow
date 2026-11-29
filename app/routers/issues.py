from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Issue, IssueComment, User
from app.permissions import (
    get_issue_or_404,
    get_project_or_404,
    require_issue_access,
    require_issue_delete_permission,
    require_project_access,
    validate_issue_assignee,
)
from app.schemas import (
    IssueCommentCreate,
    IssueCommentResponse,
    IssueCreate,
    IssuePriority,
    IssueResponse,
    IssueStatus,
    IssueStatusUpdate,
    IssueUpdate,
    MessageResponse,
)


router = APIRouter(
    prefix="",
    tags=["issues"],
)


@router.post(
    "/projects/{project_id}/issues",
    response_model=IssueResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_issue(
    project_id: int,
    data: IssueCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Issue:
    project = get_project_or_404(db, project_id)
    require_project_access(db, project, current_user)
    validate_issue_assignee(db, project, data.assignee_id)

    issue = Issue(
        title=data.title,
        description=data.description,
        priority=data.priority,
        project_id=project.id,
        creator_id=current_user.id,
        assignee_id=data.assignee_id,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


@router.get("/projects/{project_id}/issues", response_model=list[IssueResponse])
def list_project_issues(
    project_id: int,
    response: Response,
    status: IssueStatus | None = None,
    priority: IssuePriority | None = None,
    assignee_id: int | None = Query(None, gt=0),
    q: str | None = Query(None, min_length=1, max_length=200),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort: Literal["id_asc", "priority_desc"] = "id_asc",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Issue]:
    project = get_project_or_404(db, project_id)
    require_project_access(db, project, current_user)
    filters = [Issue.project_id == project.id]
    for column, value in ((Issue.status, status), (Issue.priority, priority), (Issue.assignee_id, assignee_id)):
        if value is not None:
            filters.append(column == value)
    if q:
        filters.append(Issue.title.contains(q, autoescape=True))
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(Issue).where(*filters)))
    query = select(Issue).where(*filters)
    if sort == "priority_desc":
        query = query.order_by(case({"urgent": 4, "high": 3, "medium": 2}, value=Issue.priority, else_=1).desc())
    return list(db.scalars(query.order_by(Issue.id).limit(limit).offset(offset)))


@router.get("/issues/{issue_id}", response_model=IssueResponse)
def get_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Issue:
    issue = get_issue_or_404(db, issue_id)
    require_issue_access(db, issue, current_user)
    return issue


@router.patch("/issues/{issue_id}", response_model=IssueResponse)
def update_issue(
    issue_id: int,
    data: IssueUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Issue:
    issue = get_issue_or_404(db, issue_id)
    require_issue_access(db, issue, current_user)

    update_data = data.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    if "assignee_id" in update_data:
        validate_issue_assignee(db, issue.project, update_data["assignee_id"])

    query = update(Issue).where(Issue.id == issue_id)
    expected = data.expected_updated_at
    if expected is not None:
        if expected.tzinfo:
            expected = expected.astimezone(timezone.utc).replace(tzinfo=None)
        if issue.updated_at != expected:
            raise HTTPException(409, "Issue was modified concurrently")
        query = query.where(Issue.updated_at == expected)
    if update_data:
        update_data["updated_at"] = datetime.now(timezone.utc)
        if db.execute(query.values(**update_data)).rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Issue was modified concurrently")

    db.commit()
    db.refresh(issue)
    return issue


@router.patch("/issues/{issue_id}/status", response_model=IssueResponse)
def update_issue_status(
    issue_id: int,
    data: IssueStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Issue:
    issue = get_issue_or_404(db, issue_id)
    require_issue_access(db, issue, current_user)

    previous = {"in_progress": "open", "resolved": "in_progress", "closed": "resolved"}.get(data.status)
    if data.expected_status is not None and data.expected_status != issue.status:
        raise HTTPException(409, "Issue status was modified concurrently")
    if previous is None or data.expected_status not in (None, previous):
        raise HTTPException(400, "Invalid issue status transition")
    transition = update(Issue).where(Issue.id == issue_id, Issue.status == previous)
    result = db.execute(transition.values(status=data.status, updated_at=datetime.now(timezone.utc)))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409 if data.expected_status else 400, "Invalid issue status transition")
    db.commit()
    db.refresh(issue)
    return issue


@router.delete("/issues/{issue_id}", response_model=MessageResponse)
def delete_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    issue = get_issue_or_404(db, issue_id)
    require_issue_delete_permission(issue, current_user)
    db.delete(issue)
    db.commit()
    return MessageResponse(message="Issue deleted")


@router.post("/issues/{issue_id}/comments", response_model=IssueCommentResponse, status_code=201)
def add_comment(data: IssueCommentCreate, issue: Issue = Depends(get_issue),
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    comment = IssueComment(issue_id=issue.id, author_id=user.id, body=data.body)
    db.add(comment)
    db.commit()
    return comment


@router.get("/issues/{issue_id}/comments", response_model=list[IssueCommentResponse])
def list_comments(issue: Issue = Depends(get_issue), db: Session = Depends(get_db),
                  limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return list(db.scalars(select(IssueComment).where(IssueComment.issue_id == issue.id)
                           .order_by(IssueComment.id).limit(limit).offset(offset)))
