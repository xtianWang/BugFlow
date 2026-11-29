"""Explicit additive schema initialization. Never invoked at API startup."""
from app.database import engine
from app.models import Issue, IssueComment
from app.agent.models import AgentTrace, DebugTask, DebugLease, IssueTaskLink, RepairMemory

if __name__ == "__main__":
    AgentTrace.__table__.create(engine, checkfirst=True)
    DebugTask.__table__.create(engine, checkfirst=True)
    DebugLease.__table__.create(engine, checkfirst=True)
    IssueTaskLink.__table__.create(engine, checkfirst=True)
    RepairMemory.__table__.create(engine, checkfirst=True)
    IssueComment.__table__.create(engine, checkfirst=True)
    Issue.__table_args__[0].create(engine, checkfirst=True)
    print("Agent tables initialized; existing tables unchanged")
