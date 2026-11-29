from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class DebugTask(Base):
    __tablename__ = "agent_debug_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    repository: Mapped[str] = mapped_column(String(100))
    revision: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="awaiting_authorization")
    decision: Mapped[str | None] = mapped_column(String(20))
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))


class RepairMemory(Base):
    __tablename__ = "agent_repair_memories"
    task_id: Mapped[str] = mapped_column(ForeignKey("agent_debug_tasks.id", ondelete="CASCADE"), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    issue_id: Mapped[int | None] = mapped_column(index=True)
    polarity: Mapped[str] = mapped_column(String(20))
    trust_level: Mapped[str] = mapped_column(String(30))
    touched_files: Mapped[list] = mapped_column(JSON, default=list)
    symbols: Mapped[list] = mapped_column(JSON, default=list)
    lesson: Mapped[str] = mapped_column(String(1200))
    embedding_provider: Mapped[str | None] = mapped_column(String(64))
    embedding: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))


class AgentTrace(Base):
    __tablename__ = "agent_traces"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    events: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="running")


class DebugLease(Base):
    __tablename__ = "agent_debug_leases"
    task_id: Mapped[str] = mapped_column(ForeignKey("agent_debug_tasks.id"), primary_key=True)
    token: Mapped[str] = mapped_column(String(36))
    expires_at: Mapped[float]


class IssueTaskLink(Base):
    __tablename__ = "agent_issue_task_links"
    task_id: Mapped[str] = mapped_column(ForeignKey("agent_debug_tasks.id"), primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id", ondelete="CASCADE"), index=True)
    # SQLite may reuse a deleted Issue's numeric ID when foreign keys are disabled.
    issue_created_at: Mapped[datetime]
