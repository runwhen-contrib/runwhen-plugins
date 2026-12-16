"""Error patterns in Dynamo, NIM and NATS logs (pure: log text in, counts out).

The default categories are the failures the Dynamo, vLLM/NIXL, NCCL, CUDA and NATS docs name:
NATS refusing a client ('nats: Authorization Violation' on the client, 'authentication error' on the
server), a KV-event subscriber losing its stream, CUDA and NCCL errors, slow or failing NIXL/UCX
transfers, an engine that did not start, a frontend shedding load, and memory exhaustion.
"""

import re

from k8s_dynamo_health.common import trunc
from k8s_dynamo_health.redact import redact_text

LINE_LIMIT = 300  # characters of a sample line
SCAN_CHARS = 8192  # characters of a line the patterns look at
DEFAULT_PATTERNS = {
    "nats_auth": r"authorization violation|authentication error|nats: .*(auth|permissions violation)",
    "nats_connection": r"nats: (no servers available|connection closed|timeout|stale connection)|nats.*(disconnected|reconnect)",
    "kv_events": r"kv event stream disconnected|prefix index is stale|kv[ _-]?events?.*(lag|stale|missed)",
    "cuda": r"cuda error|cudaerror|unspecified launch failure|cuda out of memory|\bxid\b",
    "nccl": r"\bnccl (warn|error)|ncclsystemerror|ncclunhandledcudaerror|ncclinternalerror",
    "nixl": r"nixl.*(slow|error|fail|timeout)|\bucx\b.*(error|retr)|ucx_retries",
    "engine": r"engine core initialization failed|worker exited|enginedeaderror|failed to (load|initialize) (the )?model",
    "overload": r"busy threshold exceeded|rejecting request|too many requests|status[=:\" ]+503\b|\b503 service unavailable",
    "oom": r"out ?of ?memory|oomkilled|outofmemoryerror",
}


def compile_patterns(patterns):
    out = []
    for name, rx in sorted((patterns or {}).items()):
        try:
            out.append((name, re.compile(str(rx)[:200], re.IGNORECASE)))
        except re.error:
            out.append((name, None))
    return out


def split_timestamp(line):
    """kubectl logs --timestamps puts an RFC 3339 time and a space before each line."""
    head, sep, rest = line.partition(" ")
    if sep and len(head) >= 20 and head[4:5] == "-" and "T" in head:
        return head, rest
    return None, line


def scan(text, patterns):
    """(lines read, {category: {count, lastLine, lastSeen}}) for one log stream."""
    found, lines = {}, 0
    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        lines += 1
        when, line = split_timestamp(raw)
        head = line[:SCAN_CHARS]
        for name, rx in patterns:
            if rx is not None and rx.search(head):
                hit = found.setdefault(name, {"count": 0, "lastLine": None, "lastSeen": None, "truncated": False})
                hit["count"] += 1
                hit["lastLine"], hit["truncated"] = trunc(redact_text(line.strip()), LINE_LIMIT)
                hit["lastSeen"] = when
    return lines, found


def merge(into, workload, pod, found):
    """Add one stream's matches to the per (workload, category) totals."""
    for name, hit in found.items():
        row = into.setdefault(
            (workload, name),
            {"workload": workload, "category": name, "count": 0, "pods": [], "lastLine": None, "lastSeen": None, "truncated": False},
        )
        row["count"] += hit["count"]
        if pod not in row["pods"] and len(row["pods"]) < 5:
            row["pods"].append(pod)
        if row["lastSeen"] is None or (hit["lastSeen"] or "") >= (row["lastSeen"] or ""):
            row["lastLine"], row["lastSeen"], row["truncated"] = hit["lastLine"], hit["lastSeen"], hit["truncated"]
