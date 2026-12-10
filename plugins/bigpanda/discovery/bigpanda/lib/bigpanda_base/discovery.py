"""discover: the organization's environments, as an rw.discovery.v1 sync.

An environment is config-like (an admin defines it with a BPQL filter), low-cardinality, and what teams
scope incident subscriptions and notes by. A resource is named by the environment's id (one path
segment); the display name is its name. The connection is the root (D160). Incidents and alerts are not
discovered: they grow per hour and arrive as events.
"""

import time

from .environments import compact, read_all
from .errors import RwError

PLATFORM = "bigpanda"
SOURCE = "bigpanda/discover"
TYPE = "environment"
BATCH = 500
LISTED = 200


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    status, reason, found = "complete", None, []
    try:
        found = [e for e in read_all(ctx) if "/" not in str(e["id"]) and str(e["id"]).strip()]
    except RwError as exc:
        if (exc.details or {}).get("status") == 403:
            status, reason = "forbidden", f"listing environments was refused: {exc}"
        elif exc.code in ("invalid_input", "permission_denied", "not_found"):
            raise
        else:
            status, reason = "failed", f"listing environments failed: {exc}"
    partition = {"type": TYPE, "parentPath": path, "status": status, "count": len(found)}
    errors = []
    if reason:
        partition["reason"] = reason
        code = "permission_denied" if status == "forbidden" else "internal"
        errors.append({"code": code, "message": reason, "scope": TYPE})
        ctx.error(code, reason, scope=TYPE)

    items, listing = [], []
    for env in found:
        doc = compact(env)
        items.append({
            "identity": {"platform": PLATFORM, "chain": [{"type": TYPE, "name": doc["id"]}]},
            "displayName": (doc["name"] or doc["id"])[:255],
            "document": doc,
        })
        listing.append({"id": doc["id"], "name": doc["name"]})

    summary = summarize({TYPE: len(found)}, [partition], errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": [partition], "summary": summary},
    }
    listing.sort(key=lambda e: (e["name"].lower(), e["id"]))
    outputs = {
        "summary": summary,
        "environments": {"total": len(listing), "items": listing[:LISTED], "omitted": max(len(listing) - LISTED, 0)},
    }
    return outputs, sync
