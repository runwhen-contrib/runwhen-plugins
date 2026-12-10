"""discover: the environment's services and hosts, as an rw.discovery.v1 sync.

A resource is named by its entity ID (`SERVICE-2B4D6F8091A3C5E7`): Dynatrace display names hold
spaces and `/`, which a resource path may not. The display name is the item's displayName. The
connection is the root (D160), so every chain starts at the discovered type.
"""

import time

from . import client
from .entities import relationships
from .errors import RwError
from .util import tag_strings, text, zone_names

PLATFORM = "dynatrace"
SOURCE = "dynatrace/discover"
BATCH = 500  # items per batch (rw.discovery.v1 itemsBatch)
PAGE_SIZE = 500
FIELDS = "+properties,+tags,+managementZones,+fromRelationships"
# discovered type -> Dynatrace entity type, and the relationships kept in its document
TYPES = {
    "service": ("SERVICE", ("runsOnHost", "calls", "runsOnProcessGroupInstance")),
    "host": ("HOST", ("isInstanceOf",)),
}


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError(
            "invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}"
        )
    return str(resource["path"])


def labels(tags):
    """Contextless tags as labels (key: value, "" for a key-only tag); the first value of a key wins."""
    out = {}
    for tag in tags or []:
        if isinstance(tag, dict) and tag.get("context", "CONTEXTLESS") == "CONTEXTLESS" and tag.get("key"):
            out.setdefault(str(tag["key"]), str(tag.get("value") or ""))
    return out


def document(entity, keep):
    rel = relationships(entity.get("fromRelationships"))
    return {
        "entityId": entity["entityId"],
        "entityType": entity.get("type") or "",
        "displayName": entity.get("displayName") or "",
        "properties": entity.get("properties") or {},
        "tags": tag_strings(entity.get("tags")),
        "managementZones": zone_names(entity.get("managementZones")),
        "fromRelationships": {k: v for k, v in rel.items() if k in keep},
    }


def read_type(ctx, kind, entity_filter, max_items):
    """(entities, status, reason) for one discovered type."""
    dt_type, _ = TYPES[kind]
    selector = f'type("{dt_type}")' + (f",{entity_filter}" if entity_filter else "")
    max_pages = -(-max_items // PAGE_SIZE)
    try:
        found, total, more = client.pages(
            ctx,
            "entities",
            {"entitySelector": selector, "fields": FIELDS, "pageSize": min(PAGE_SIZE, max_items)},
            "entities",
            max_pages,
        )
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status == 403:
            return [], "forbidden", f"listing {dt_type} entities was refused: {exc}"
        if exc.code in ("invalid_input", "permission_denied", "not_found"):
            raise
        return [], "failed", f"listing {dt_type} entities failed: {exc}"
    found = [e for e in found if isinstance(e, dict) and e.get("entityId")]
    if more or len(found) > max_items:
        return found[:max_items], "failed", (
            f"{total} {dt_type} entities match and maxItems is {max_items}: the partition is not "
            "complete, so nothing is swept; narrow entityFilter or raise maxItems"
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


def discover(ctx, entity_filter, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    entity_filter = text(entity_filter, "entityFilter", required=False).strip(",")
    items, partitions, counts, errors, listing = [], [], {}, [], []
    for kind, (dt_type, keep) in TYPES.items():
        found, status, reason = read_type(ctx, kind, entity_filter, max_items)
        partition = {"type": kind, "parentPath": path, "status": status, "count": len(found)}
        if reason:
            partition["reason"] = reason
            code = "permission_denied" if status == "forbidden" else "internal"
            errors.append({"code": code, "message": reason, "scope": kind})
            ctx.error(code, reason, scope=kind)
        partitions.append(partition)
        counts[kind] = len(found)
        for entity in found:
            item = {
                "identity": {"platform": PLATFORM, "chain": [{"type": kind, "name": entity["entityId"]}]},
                "displayName": (entity.get("displayName") or entity["entityId"])[:255],
                "document": document(entity, keep),
            }
            entity_labels = labels(entity.get("tags"))
            if entity_labels:
                item["labels"] = entity_labels
            items.append(item)
            listing.append({"type": kind, "entityId": entity["entityId"], "displayName": entity.get("displayName") or ""})

    summary = summarize(counts, partitions, errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {"summary": summary, "entities": {"total": len(listing), "items": listing[:200], "omitted": max(len(listing) - 200, 0)}}
    return outputs, sync
