from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routers import auth, issues, projects
from app.routers import agent


app = FastAPI(title="BugFlow API")

app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(issues.router)
app.include_router(agent.router)
app.mount("/ui", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
