"""discover: the server's computers (agents) and policies, as an rw.discovery.v1 sync.

A resource is named by its App Control id (`1201`, `12`): computer names are `DOMAIN\\HOST`
(a backslash, which browsers and some tooling read as a path separator) and policy names hold
spaces, so neither fits one path segment. The name is the item's displayName and is in the
document. The connection is the root (D160): computer and policy are siblings under it, and a
computer is `governed_by` its policy (the computer's policyId, stated by App Control).

Deleted and uninstalled computers are not discovered. Fields that change on every poll
(lastPollDate, clVersion, cache and queue sizes) stay out of the document, so a sync changes a
computer only when something about it changed.
"""

import time

from . import client
from .computers import compact as compact_computer
from .errors import RwError
from .policies import compact as compact_policy
from .util import condition, text

PLATFORM = "carbon-black-app-control"
SOURCE = "carbon-black-app-control/discover"
BATCH = 500  # items per batch (rw.discovery.v1 itemsBatch)
PAGE_SIZE = 500
LISTED = 200
COMPUTER_BASE = ("deleted:false", "uninstalled:false")
COMPUTER_KEYS = (
    "id", "name", "hostName", "domain", "description", "computerTag", "policyId", "policyName",
    "enforcementLevel", "enforcement", "disconnectedEnforcementLevel", "disconnectedEnforcement",
    "connected", "daysOffline", "isActive", "ipAddress", "osShortName", "agentVersion",
    "hasHealthCheckErrors", "policyStatus", "upgradeStatus", "tamperProtectionActive", "template",
)
POLICY_KEYS = (
    "id", "name", "description", "packageName", "enforcementLevel", "enforcement",
    "disconnectedEnforcementLevel", "disconnectedEnforcement", "totalComputers", "connectedComputers",
    "disconnectedComputers", "atEnforcementComputers", "automatic", "readOnly", "hidden",
    "reputationEnabled", "allowAgentUpgrades", "dateModified",
)


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError(
            "invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}"
        )
    return str(resource["path"])


def computer_document(c):
    view = compact_computer(c)
    doc = {k: view[k] for k in COMPUTER_KEYS}
    doc["policyRef"] = str(view["policyId"]) if view["policyId"] is not None else None
    return doc


def policy_document(p):
    view = compact_policy(p)
    return {k: view[k] for k in POLICY_KEYS}


def read(ctx, obj, conds, max_items):
    """(objects, status, reason) for one discovered type."""
    try:
        found, more = client.collect(ctx, obj, conds, "id ASC", PAGE_SIZE, max_items)
    except RwError as exc:
        status = client.status_of(exc)
        if status in (401, 403):
            return [], "forbidden", f"listing {obj} was refused (HTTP {status}): {exc}"
        if exc.code in ("rate_limited", "internal") and status is not None:
            return [], "failed", f"listing {obj} failed: {exc}"
        raise   # unreachable, timeout, no credential, a bad filter: nothing to report

    found = [o for o in found if o.get("id") is not None]
    if more:
        return found, "failed", (
            f"more than {max_items} {obj} objects match and maxItems is {max_items}: the partition is not "
            "complete, so nothing is swept; narrow computerFilter or raise maxItems"
        )
    return found, "complete", None


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx, computer_filter, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    computer_filter = text(computer_filter, "computerFilter", required=False)
    extra = [condition(computer_filter)] if computer_filter else []
    plan = [
        ("computer", "computer", list(COMPUTER_BASE) + extra, computer_document),
        ("policy", "policy", [], policy_document),
    ]
    items, partitions, counts, errors, listing = [], [], {}, [], []
    for kind, obj, conds, document in plan:
        found, status, reason = read(ctx, obj, conds, max_items)
        partition = {"type": kind, "parentPath": path, "status": status, "count": len(found)}
        if reason:
            partition["reason"] = reason
            code = "permission_denied" if status == "forbidden" else "internal"
            errors.append({"code": code, "message": reason, "scope": kind})
            ctx.error(code, reason, scope=kind)
        partitions.append(partition)
        counts[kind] = len(found)
        for row in found:
            doc = document(row)
            name = str(row["id"])
            item = {
                "identity": {"platform": PLATFORM, "chain": [{"type": kind, "name": name}]},
                "displayName": (doc.get("name") or name)[:255],
                "document": doc,
            }
            if kind == "computer":
                labels = {k: doc[k] for k in ("domain", "hostName") if doc.get(k)}
                if labels:
                    item["labels"] = labels
            items.append(item)
            listing.append({"type": kind, "id": name, "name": doc.get("name") or ""})

    if all(p["status"] == "forbidden" for p in partitions):
        # App Control answers 401 to a bad token as well as to a missing permission.
        raise RwError(
            "permission_denied",
            "App Control refused every read (HTTP 401/403): the API token is invalid, or its console user "
            "has neither View computers nor View policies",
        )
    summary = summarize(counts, partitions, errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {
        "summary": summary,
        "resources": {"total": len(listing), "items": listing[:LISTED], "omitted": max(len(listing) - LISTED, 0)},
    }
    return outputs, sync
