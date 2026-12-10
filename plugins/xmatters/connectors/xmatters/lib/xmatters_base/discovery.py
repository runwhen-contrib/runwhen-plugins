"""discover: the instance's groups, as an rw.discovery.v1 sync.

A group is the unit a team owns in xMatters: who gets paged, on which shift, escalating to whom.
A resource is named by the group's id (a UUID): group names hold spaces and `/`, which a resource
path may not. The name is the item's displayName. The connection is the root (D160).
"""

import time

from . import client
from .errors import RwError
from .groups import GROUP_TYPES, compact
from .util import choices

PLATFORM = "xmatters"
SOURCE = "xmatters/discover"
BATCH = 500  # items per batch (rw.discovery.v1 itemsBatch)
LISTED = 200


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def read_groups(ctx, group_types, max_items):
    """(groups, status, reason)."""
    params = {"embed": ["supervisors"], "sortBy": "NAME", "sortOrder": "ASCENDING"}
    if len(group_types) == 1:
        params["groupType"] = group_types[0]
    try:
        found, total, more = client.pages(ctx, "groups", params, max_items)
    except RwError as exc:
        if client.status_of(exc) == 403:
            return [], "forbidden", f"listing groups was refused: {exc}"
        if exc.code in ("invalid_input", "permission_denied", "not_found"):
            raise
        return [], "failed", f"listing groups failed: {exc}"
    found = [g for g in found if isinstance(g, dict) and g.get("id")]
    if group_types:
        found = [g for g in found if str(g.get("groupType") or "") in group_types]
    if more:
        return found, "failed", (
            f"{total} groups match and maxItems is {max_items}: the partition is not complete, so "
            "nothing is swept; set groupTypes or raise maxItems"
        )
    return found, "complete", None


def discover(ctx, group_types, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    group_types = choices(group_types, GROUP_TYPES, "groupTypes")
    found, status, reason = read_groups(ctx, group_types, int(max_items))
    partition = {"type": "group", "parentPath": path, "status": status, "count": len(found)}
    errors = []
    if reason:
        partition["reason"] = reason
        code = "permission_denied" if status == "forbidden" else "internal"
        errors.append({"code": code, "message": reason, "scope": "group"})
        ctx.error(code, reason, scope="group")

    items, listing = [], []
    for group in found:
        doc = compact(group)
        items.append(
            {
                "identity": {"platform": PLATFORM, "chain": [{"type": "group", "name": doc["id"]}]},
                "displayName": (doc["targetName"] or doc["id"])[:255],
                "document": doc,
            }
        )
        listing.append({"id": doc["id"], "targetName": doc["targetName"], "groupType": doc["groupType"]})

    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    totals[status] += 1
    summary = {
        "counts": {"group": len(found)},
        "partitions": totals,
        "durationMs": int((time.monotonic() - started) * 1000),
    }
    if errors:
        summary["errors"] = errors
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": [partition], "summary": summary},
    }
    outputs = {
        "summary": summary,
        "groups": {"total": len(listing), "items": listing[:LISTED], "omitted": max(len(listing) - LISTED, 0)},
    }
    return outputs, sync
