# BugFlow and MiniLLM-Gateway

`BugFlow → MiniLLM-Gateway → upstream`. BugFlow's `app.agent.llm.LLM.complete` sends an authenticated POST to `/v1/chat/completions`. In the lab, MiniLLM routes the first request to its mock upstream and can serve the repeated request from cache. The verifier exercises plain assistant messages. Agent workflows that require tool calls need an upstream and gateway that preserve tool-call requests and responses.

## Verify from PowerShell

Run from the BugFlow checkout with its dependencies installed and MiniLLM-Gateway installed in the sibling project's virtual environment.

```powershell
.\.venv\Scripts\python.exe scripts/verify_gateway_integration.py
```

The script starts both companion services on temporary loopback ports, reads gateway metrics before and after each real BugFlow call, and stops both processes on exit. Use `--gateway-python <python.exe>` to select a different companion environment, or `--gateway-url http://127.0.0.1:8000/v1` to verify a running mock-backed gateway. An existing gateway can have a warm cache and other traffic.

Windows verification (2026-12-02): the gateway logged `MISS` then `HIT`. The verifier printed:

```text
Call 1: Mock reply: BugFlow gateway verification
Call 2: Mock reply: BugFlow gateway verification
Metrics delta: HTTP 200 +2, cache hits +1
PASS
```

## Run the services locally

From the BugFlow directory, run each companion executable in a separate PowerShell terminal. Their defaults connect the gateway on port 8000 to the mock on port 8001.

```powershell
..\MiniLLM-Gateway\.venv\Scripts\minillm-mock.exe
```

```powershell
..\MiniLLM-Gateway\.venv\Scripts\minillm-gateway.exe
```

Start BugFlow in a third terminal with a dedicated lab database. The initialization command creates the tables for both the API and the agent.

```powershell
$env:BUGFLOW_SECRET_KEY = (.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
$env:BUGFLOW_DATABASE_URL = 'sqlite:///gateway-lab.sqlite3'
$env:BUGFLOW_LLM_BASE_URL = 'http://127.0.0.1:8000/v1'
$env:BUGFLOW_LLM_MODEL = 'mock'
$env:BUGFLOW_LLM_API_KEY = 'bugflow-lab'
.\.venv\Scripts\python.exe -c "from app.database import Base, engine; import app.models, app.agent.models; Base.metadata.create_all(engine)"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

Open BugFlow at `http://127.0.0.1:8080/ui/`. The chat client accepts HTTP for the mock model and public lab key on loopback or the Compose hostname `gateway`. Use HTTPS for provider credentials.

## Run with Docker Compose

Keep the two checkouts in sibling directories. From a fresh PowerShell terminal in BugFlow, run the commands below. Compose uses the internal gateway URL and stores SQLite in `bugflow-data`. The verified run above used local Python processes, not Compose or PostgreSQL.

```powershell
$env:BUGFLOW_SECRET_KEY = (.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose --profile gateway up --build -d
docker compose exec bugflow python -c "from app.database import Base, engine; import app.models, app.agent.models; Base.metadata.create_all(engine)"
.\.venv\Scripts\python.exe scripts/verify_gateway_integration.py --gateway-url http://127.0.0.1:8000
docker compose --profile gateway down
```

BugFlow listens on host port 8080. The gateway exposes health and metrics on loopback port 8000. The mock is reachable within Compose at `http://mock:8001`.

For the PostgreSQL lab, set `BUGFLOW_DATABASE_URL=postgresql+psycopg://bugflow:bugflow-lab@postgres:5432/bugflow` before startup and add `--profile postgres` to the Compose commands. Use `up --build -d --wait` so PostgreSQL passes its healthcheck before running schema initialization. If overriding the lab password via `POSTGRES_PASSWORD`, update the database URL to match. The image includes the optional driver. For a host-side Python environment install it with `python -m pip install -r requirements-postgres.txt`.
