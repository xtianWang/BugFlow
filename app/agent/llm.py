import json
import os
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit
import httpx


ERRORS = {
    "llm_not_configured": "Set BUGFLOW_LLM_API_KEY and BUGFLOW_LLM_MODEL on the backend.",
    "llm_invalid_config": "Check LLM configuration: HTTPS base URL without credentials/query; valid key and model required.",
    "llm_auth_failed": "Provider authentication rejected; check the backend API key and permissions.",
    "llm_model_or_endpoint_not_found": "Check BUGFLOW_LLM_MODEL and BUGFLOW_LLM_BASE_URL.",
    "llm_tools_unsupported": "Provider did not honor required tool calling; choose a compatible model and endpoint.",
    "llm_request_rejected": "Provider rejected the request; check model and Chat Completions compatibility.",
    "llm_rate_limited": "Provider rate limit reached; retry later.",
    "llm_unavailable": "Provider unavailable after bounded retries.",
    "llm_timeout": "Provider request timed out.",
    "llm_invalid_response": "Provider returned an invalid or oversized response.",
    "llm_secret_echo": "Provider response blocked because it contained the configured credential.",
    "llm_token_budget_exceeded": "Execution token budget exceeded.",
    "llm_failed": "Agent model failed.",
}


class ModelError(RuntimeError):
    def __init__(self, code="llm_failed"):
        self.code = code if code in ERRORS else "llm_failed"
        super().__init__(ERRORS[self.code])


def contains_credential(value, key):
    if isinstance(value, str):
        return key in value
    if isinstance(value, dict):
        return any(contains_credential(k, key) or contains_credential(v, key) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_credential(item, key) for item in value)
    return False


@dataclass(frozen=True)
class Settings:
    key: str = field(repr=False)
    model: str
    base: str
    thinking: str | None = None

    budget: int | None = None

    @classmethod
    def load(cls):
        key = os.getenv("BUGFLOW_LLM_API_KEY", "").strip()
        model = os.getenv("BUGFLOW_LLM_MODEL", "").strip()
        base = os.getenv("BUGFLOW_LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
        thinking = os.getenv("BUGFLOW_LLM_THINKING", "").strip() or None
        value = os.getenv("BUGFLOW_LLM_MAX_TOKENS_BUDGET", "")
        try:
            budget = int(value) if value else None
            if value and (not value.isascii() or not value.isdecimal() or budget < 100):
                raise ValueError()
        except ValueError:
            raise ModelError("llm_invalid_config") from None
        if thinking not in (None, "disabled"):
            raise ModelError("llm_invalid_config")
        if not key or not model:
            raise ModelError("llm_not_configured")
        validate_endpoint(base, key, model, allow_mock_http=True)
        return cls(key, model, base, thinking, budget)


def validate_endpoint(base, key, model, *, allow_mock_http=False):
    """Validate a credential-bearing model service endpoint before any request."""
    try:
        url = urlsplit(base)
        _ = url.port
        lab_http = (allow_mock_http and url.scheme == "http"
                    and url.hostname in {"127.0.0.1", "localhost", "::1", "gateway"}
                    and key == "bugflow-lab" and model == "mock")
        if ((url.scheme != "https" and not lab_http) or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment
            or any(c.isspace() or ord(c) < 32 for c in base) or "\\" in base
            or base.endswith("/chat/completions")
            or any(ord(c) < 32 or ord(c) > 126 for c in key)
            or any(c.isspace() for c in key) or any(ord(c) < 32 for c in model)):
            raise ValueError()
    except ValueError:
        raise ModelError("llm_invalid_config") from None


class Usage:
    def __init__(self, checkpoint=lambda: None):
        self.requests = self.probe_requests = self.unreported_requests = 0
        self.prompt_tokens = self.completion_tokens = self.total_tokens = 0
        self.checkpoint = checkpoint

    def summary(self):
        return {name: getattr(self, name) for name in (
            "requests", "probe_requests", "unreported_requests", "prompt_tokens",
            "completion_tokens", "total_tokens")} | {
                "usage_complete": self.requests > 0 and self.unreported_requests == 0}

    def start(self, probe=False):
        self.requests += 1
        self.probe_requests += int(probe)
        self.unreported_requests += 1
        self.checkpoint()

    def record(self, raw):
        if not isinstance(raw, dict):
            return
        def count(name):
            n = raw.get(name)
            return n if type(n) is int and n >= 0 else None
        prompt, completion, total = (count(k) for k in (
            "prompt_tokens", "completion_tokens", "total_tokens"))
        if prompt is not None and completion is not None and "total_tokens" not in raw:
            total = prompt + completion
        self.prompt_tokens += prompt or 0
        self.completion_tokens += completion or 0
        self.total_tokens += total if total is not None else (prompt or 0) + (completion or 0)
        if None not in (prompt, completion, total):
            self.unreported_requests -= 1
        self.checkpoint()


class ModelRun:
    """Keep one meter per execution, including for injected scripted models."""
    def __init__(self, llm, checkpoint=lambda: None):
        self.llm = llm
        self.usage = Usage(checkpoint)

    def complete(self, messages, tools):
        if isinstance(self.llm, LLM):
            return self.llm.complete(messages, tools, usage=self.usage)
        self.usage.start()
        return self.llm.complete(messages, tools)


class LLM:
    """Real Chat Completions tool calling; no fallback answers."""
    def __init__(self):
        self.usage = Usage()
        self._verified = None
        self.execution_guard = None
        self.execution_deadline = None

    def _guard(self):
        if self.execution_guard is not None:
            self.execution_guard()
        remaining = 30 if self.execution_deadline is None else self.execution_deadline - time.monotonic()
        if remaining <= 0:
            from app.agent.sandbox import ExecutionTimeout
            raise ExecutionTimeout("Execution time budget exceeded")
        return min(30, remaining)

    def complete(self, messages, tools, *, usage=None):
        usage = usage or self.usage
        settings = Settings.load()
        if tools and self._verified != settings:
            probe = self._request(settings,
                [{"role": "user", "content": "Call capability_probe with no arguments."}],
                [function("capability_probe", "Harmless capability check; no execution", {})], "required", usage)
            calls = probe.get("tool_calls") or []
            if (len(calls) != 1 or calls[0]["function"]["name"] != "capability_probe"
                or json.loads(calls[0]["function"]["arguments"]) != {}):
                raise ModelError("llm_tools_unsupported")
            self._verified = settings
        return self._request(settings, messages, tools, "auto", usage)

    def refine_once(self, messages, usage):
        return self._request(Settings.load(), messages, [], "auto", usage, attempts=1)

    def _request(self, settings, messages, tools, choice, usage=None, *, attempts=2):
        usage = usage or self.usage
        payload = {"model": settings.model, "messages": messages, "max_tokens": 2000}
        if settings.thinking is not None:
            payload["thinking"] = {"type": settings.thinking}
        if tools:
            payload.update(tools=tools, tool_choice=choice)
        for attempt in range(attempts):
            timeout = self._guard()
            if settings.budget and usage.total_tokens > settings.budget:
                raise ModelError("llm_token_budget_exceeded")
            usage.start(choice == "required")
            try:
                with httpx.Client(timeout=timeout, trust_env=False) as client:
                    with client.stream("POST", settings.base + "/chat/completions",
                        headers={"Authorization": f"Bearer {settings.key}"}, json=payload) as response:
                        body = bytearray()
                        deadline = time.monotonic() + 30
                        for chunk in response.iter_bytes():
                            self._guard()
                            if time.monotonic() > deadline:
                                raise ModelError("llm_timeout")
                            body.extend(chunk)
                            if len(body) > 128_000:
                                raise ModelError("llm_invalid_response")
                        response.raise_for_status()
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError()
                usage.record(data.get("usage"))
                if settings.budget and usage.total_tokens > settings.budget:
                    raise ModelError("llm_token_budget_exceeded")
                self._guard()
                message = data["choices"][0]["message"]
                if not isinstance(message, dict):
                    raise ValueError()
                if contains_credential(message, settings.key):
                    raise ModelError("llm_secret_echo")
                content = message.get("content")
                if content is not None and not isinstance(content, str):
                    raise ValueError()
                calls = message.get("tool_calls")
                if calls is not None:
                    if not isinstance(calls, list):
                        raise ValueError()
                    ids = set()
                    for call in calls:
                        if (not isinstance(call, dict) or call.get("type") != "function"
                            or not isinstance(call.get("id"), str) or not call["id"]
                            or call["id"] in ids or not isinstance(call.get("function"), dict)):
                            raise ValueError()
                        ids.add(call["id"])
                        fn = call["function"]
                        if (not isinstance(fn.get("name"), str) or not fn["name"]
                            or not isinstance(fn.get("arguments"), str)
                            or not isinstance(json.loads(fn["arguments"]), dict)):
                            raise ValueError()
                        if contains_credential(json.loads(fn["arguments"]), settings.key):
                            raise ModelError("llm_secret_echo")
                return message
            except httpx.HTTPStatusError as error:
                if attempt + 1 < attempts and (error.response.status_code == 429 or error.response.status_code >= 500):
                    time.sleep(0.2)
                    continue
                status = error.response.status_code
                try:
                    provider_error = json.loads(body).get("error", {})
                    unsupported = isinstance(provider_error, dict) and (
                        provider_error.get("param") in ("tools", "tool_choice")
                        or provider_error.get("code") in ("unsupported_tools", "tool_calling_not_supported"))
                except (ValueError, AttributeError):
                    unsupported = False
                if status in (400, 422) and unsupported:
                    raise ModelError("llm_tools_unsupported") from None
                code = {401: "llm_auth_failed", 403: "llm_auth_failed",
                        404: "llm_model_or_endpoint_not_found", 429: "llm_rate_limited"}.get(status)
                # Do not expose or persist arbitrary provider error bodies.
                raise ModelError(code or ("llm_unavailable" if status >= 500 else "llm_request_rejected")) from None
            except httpx.TransportError as error:
                if attempt + 1 < attempts:
                    continue
                raise ModelError("llm_timeout" if isinstance(error, httpx.TimeoutException) else "llm_unavailable") from None
            except (ValueError, KeyError, IndexError, TypeError):
                raise ModelError("llm_invalid_response") from None


def function(name, description, properties, required=None):
    return {"type": "function", "function": {"name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required if required is not None else list(properties),
                       "additionalProperties": False}}}
