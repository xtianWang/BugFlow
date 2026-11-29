"""Optional bounded HTTPS embedding batches. Fail open to local retrieval."""

from collections import OrderedDict
from threading import Lock
from hashlib import sha256
import json
import math
import os

import httpx

from app.agent.llm import ModelError, validate_endpoint


def provider_id():
    model = os.getenv("BUGFLOW_EMBEDDING_MODEL", "").strip()
    base = os.getenv("BUGFLOW_EMBEDDING_BASE_URL") or os.getenv(
        "BUGFLOW_LLM_BASE_URL", "https://api.openai.com/v1"
    )
    return sha256((base + "\0" + model).encode()).hexdigest() if model else None


_cache = OrderedDict()
_lock = Lock()


def vectors(texts, transport=None):
    provider = provider_id()
    if not provider or not texts:
        return None
    key = os.getenv("BUGFLOW_EMBEDDING_API_KEY") or os.getenv("BUGFLOW_LLM_API_KEY", "")
    namespace = sha256((provider + key).encode()).digest()
    keys = [(namespace, sha256(t[:4000].encode()).digest()) for t in texts]
    with _lock:
        available = {k: _cache[k] for k in keys if k in _cache}
    missing = {k: t for k, t in zip(keys, texts) if k not in available}
    if missing:
        fetched = _fetch(list(missing.values()), transport)
        if fetched is None:
            return None
        added = dict(zip(missing, fetched))
        available.update(added)
        with _lock:
            _cache.update(added)
            while len(_cache) > 512:
                _cache.popitem(last=False)
    return [available[k] for k in keys]


def _fetch(texts, transport):
    model = os.getenv("BUGFLOW_EMBEDDING_MODEL", "").strip()
    if not model or not texts:
        return None
    base = (
        (
            os.getenv("BUGFLOW_EMBEDDING_BASE_URL")
            or os.getenv("BUGFLOW_LLM_BASE_URL", "https://api.openai.com/v1")
        )
        .strip()
        .rstrip("/")
    )
    key = (
        os.getenv("BUGFLOW_EMBEDDING_API_KEY") or os.getenv("BUGFLOW_LLM_API_KEY", "")
    ).strip()
    if not key:
        return None
    result = []
    try:
        validate_endpoint(base, key, model)
        with httpx.Client(transport=transport, trust_env=False, timeout=5) as client:
            for start in range(0, len(texts), 32):
                batch = [t[:4000] for t in texts[start : start + 32]]
                with client.stream(
                    "POST",
                    base + "/embeddings",
                    headers={"Authorization": "Bearer " + key},
                    json={"model": model, "input": batch},
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_bytes(65536):
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            return None
                rows = sorted(json.loads(body)["data"], key=lambda r: r["index"])
                if [r["index"] for r in rows] != list(range(len(batch))):
                    return None
                for row in rows:
                    vector = row["embedding"]
                    if (
                        not isinstance(vector, list)
                        or not 0 < len(vector) <= 1536
                        or (result and len(vector) != len(result[0]))
                    ):
                        return None
                    norm = math.hypot(*vector)
                    if not norm or not math.isfinite(norm):
                        return None
                    result.append([x / norm for x in vector])
        return result
    except (
        ModelError,
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        RecursionError,
    ):
        return None
