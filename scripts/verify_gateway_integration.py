"""Verify BugFlow chat completions against a local MiniLLM-Gateway."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.agent.llm import LLM, Settings


@contextmanager
def service(python, factory, ready_path, env, http):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    runner = """import sys, threading, uvicorn
server = uvicorn.Server(uvicorn.Config(sys.argv[1], factory=True, host='127.0.0.1',
    port=int(sys.argv[2]), log_level='warning', access_log=False))
def wait_for_parent():
    sys.stdin.buffer.read()
    server.should_exit = True
threading.Thread(target=wait_for_parent, daemon=True).start()
server.run()
"""
    process = subprocess.Popen([python, "-c", runner, factory, str(port)],
                               stdin=subprocess.PIPE, env=os.environ | env)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"{factory} exited with status {process.returncode}")
            try:
                if http.get(url + ready_path).is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError(f"{factory} startup timed out")
        yield url
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                # Windows venv launchers can own a child interpreter.
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, check=False)
            else:
                process.kill()
            process.wait(timeout=5)


def verify(url, http, isolated):
    root = url.rstrip("/").removesuffix("/v1")
    os.environ.update(BUGFLOW_LLM_BASE_URL=root + "/v1", BUGFLOW_LLM_MODEL="mock",
                      BUGFLOW_LLM_API_KEY="bugflow-lab")
    Settings.load()

    def metrics():
        response = http.get(root + "/metrics")
        response.raise_for_status()
        return response.json()

    initial = metrics()
    previous = initial
    client = LLM()
    prompt = "BugFlow gateway verification"
    for index in (1, 2):
        message = client.complete([{"role": "user", "content": prompt}], [])
        if message.get("role") != "assistant" or message.get("content") != "Mock reply: " + prompt:
            raise RuntimeError(f"Unexpected mock response on call {index}")
        current = metrics()
        if current["status_codes"].get("200", 0) <= previous["status_codes"].get("200", 0):
            raise RuntimeError(f"Missing successful completion metric for call {index}")
        print(f"Call {index}: {message['content']}")
        previous = current
    successes = current["status_codes"]["200"] - initial["status_codes"].get("200", 0)
    hits = current["cache_hits"] - initial["cache_hits"]
    if isolated and (successes, hits) != (2, 1):
        raise RuntimeError("Expected two HTTP 200 completions and one cache hit")
    print(f"Metrics delta: HTTP 200 +{successes}, cache hits +{hits}")
    print("PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-python", type=Path,
                        default=ROOT.parent / "MiniLLM-Gateway" / ".venv" /
                        ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    parser.add_argument("--gateway-url", help="Existing mock-backed gateway root or /v1 URL")
    args = parser.parse_args()
    with ExitStack() as stack:
        http = stack.enter_context(httpx.Client(timeout=2, trust_env=False))
        url = args.gateway_url
        if not url:
            mock = stack.enter_context(service(args.gateway_python,
                "minillm_gateway.mock_upstream:create_mock_app", "/metrics",
                {"MINILLM_MOCK_CONFIG": "{}"}, http))
            config = {"upstreams": [{"name": "mock", "base_url": mock}]}
            url = stack.enter_context(service(args.gateway_python,
                "minillm_gateway.main:create_app", "/health",
                {"MINILLM_CONFIG": json.dumps(config)}, http))
        verify(url, http, not args.gateway_url)


if __name__ == "__main__":
    main()
