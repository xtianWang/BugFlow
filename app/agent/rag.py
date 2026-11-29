"""Field-weighted Okapi BM25, technical signatures and reciprocal rank fusion."""

import math
import re
from collections import Counter, defaultdict

from app.agent.embeddings import vectors

GROUPS = (
    ("描述", "说明", "备注", "description"),
    ("清空", "置空", "null", "clear", "omitted"),
    ("丢失", "消失", "不见"),
    ("登录", "登陆", "login"),
    ("过期", "失效", "expired"),
    ("名额", "容量", "capacity"),
    ("重复", "重复提交", "duplicate"),
    ("权限", "授权", "permission", "scope", "403", "租户", "越权"),
    ("transition", "lifecycle", "skip", "跳级", "流转", "状态"),
    ("pagination", "offset", "count", "tiebreak", "分页", "翻页"),
    ("race", "concurrency", "lock", "409", "并发", "竞态"),
    ("lease", "timeout", "租约", "超时"),
    ("cascade", "foreign_key", "级联", "外键"),
    ("token", "jwt", "令牌"),
    ("404", "missing", "找不到"),
    ("rollback", "atomic", "事务", "回滚"),
)
WORD = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")
TECH = re.compile(
    r"(?<![\w{}./-])(?:/?[\w{}.-]+/)+[\w{}.-]+|\b(?:[A-Za-z]\w*_\w+|[A-Z][a-z]+[A-Z]\w*|GET|POST|PATCH|DELETE|PUT|[45]\d\d|SELECT|INSERT|UPDATE|JOIN|WHERE|rowcount)\b"
)


def tokens(text, expand=True):
    result = []
    for word in WORD.findall(text.casefold()):
        if word[0] >= "\u3400":
            result.extend(word[i : i + 2] for i in range(len(word) - 1))
        elif word not in {"the", "a", "to", "is", "of", "in", "and", "for", "on"}:
            result.append(word)
    if expand:
        seen = set(result)
        for canonical, *aliases in GROUPS:
            if seen.intersection((canonical, *aliases)):
                result.append(canonical)
    return result


def symbols(text):
    identifiers = re.findall(
        r"\b(?:def|class)\s+([A-Za-z_]\w*)|\b([A-Za-z_]\w*)\(", text
    )
    return set(TECH.findall(text)) | {name or call for name, call in identifiers}


def rank(query, documents, expand=True, *, stored=None, embeddings=True):
    """Documents map stable IDs to sequences of (text, field weight)."""
    corpus = {}
    df = Counter()
    signatures = {}
    texts = {}
    for key, fields in documents.items():
        freq = Counter()
        for value, weight in fields:
            for term, count in Counter(tokens(value, expand)).items():
                freq[term] += weight * count
        corpus[key] = freq
        df.update(freq.keys())
        texts[key] = "\n".join(value for value, _ in fields)
        signatures[key] = symbols(texts[key])
    if not corpus or not query.strip():
        return []
    n = len(corpus)
    avg = sum(c.total() for c in corpus.values()) / n or 1
    qt, qs = set(tokens(query, expand)), symbols(query)
    channels = defaultdict(list)
    details = {}
    for key, freq in corpus.items():
        terms = qt.intersection(freq)
        hits = qs & signatures[key]
        norm = 1.5 * (0.25 + 0.75 * freq.total() / avg)
        score = sum(
            math.log1p((n - df[t] + 0.5) / (df[t] + 0.5))
            * freq[t]
            * 2.5
            / (freq[t] + norm)
            for t in sorted(terms)
        )
        if score:
            channels["bm25"].append((key, score))
        if hits:
            channels["symbol"].append((key, len(hits)))
        details[key] = dict(
            matched_terms=sorted(terms),
            matched_symbols=sorted(hits),
            channels=[],
            score=0.0,
        )
    stored = stored or {}
    missing = [key for key in texts if key not in stored]
    embedded = vectors([query, *(texts[key] for key in missing)]) if embeddings else None
    if embedded:
        q, *docs = embedded
        for key, doc in (stored | dict(zip(missing, docs))).items():
            if len(q) != len(doc):
                continue
            similarity = sum(x * y for x, y in zip(q, doc))
            if similarity >= 0.60:
                channels["embedding"].append((key, similarity))
    for name, rows in channels.items():
        for position, (key, _) in enumerate(
            sorted(rows, key=lambda x: (-x[1], x[0])), 1
        ):
            item = details[key]
            item["score"] += (1.5 if name == "symbol" else 1) / (60 + position)
            item["channels"].append(name)
    for item in details.values():
        item["retrieval_channels"] = item["channels"]
    return sorted(
        ((k, v) for k, v in details.items() if v["score"]),
        key=lambda pair: (-pair[1]["score"], pair[0]),
    )
