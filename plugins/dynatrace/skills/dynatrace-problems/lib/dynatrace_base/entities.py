"""Monitored entities v2: find entities by selector, read one with its properties and relationships.

https://docs.dynatrace.com/docs/dynatrace-api/environment-api/entity-v2
"""

from . import client
from .errors import RwError
from .util import clamp, criterion, iso, join, quote, tag_strings, text, timeframe, zone_names

PAGE_SIZE = 500
LIST_FIELDS = "+properties,+tags,+managementZones,+lastSeenTms,+firstSeenTms"
DETAIL_FIELDS = (
    "+properties,+tags,+managementZones,+fromRelationships,+toRelationships,+lastSeenTms,+firstSeenTms,+icon"
)
MAX_RELATED = 50


def relationships(block):
    """{relation: [entity id, ...]} from Dynatrace's {relation: [{id, type}, ...]}, bounded."""
    out = {}
    for name, refs in (block or {}).items():
        ids = [r.get("id") for r in refs or [] if isinstance(r, dict) and r.get("id")]
        if ids:
            out[name] = ids[:MAX_RELATED]
    return out


def compact(entity, detail=False):
    out = {
        "entityId": entity.get("entityId") or "",
        "type": entity.get("type") or "",
        "displayName": entity.get("displayName") or "",
        "properties": entity.get("properties") or {},
        "tags": tag_strings(entity.get("tags")),
        "managementZones": zone_names(entity.get("managementZones")),
        "firstSeen": iso(entity.get("firstSeenTms")),
        "lastSeen": iso(entity.get("lastSeenTms")),
    }
    if detail:
        out["fromRelationships"] = relationships(entity.get("fromRelationships"))
        out["toRelationships"] = relationships(entity.get("toRelationships"))
    return out


def build_selector(entity_selector, entity_type, name, tag, zone):
    """The caller's entitySelector, or one built from type, name (contains), tag and zone."""
    entity_selector = text(entity_selector, "entitySelector", required=False)
    if entity_selector:
        return entity_selector
    entity_type = text(entity_type, "type", required=False).upper()
    if not entity_type:
        raise RwError("invalid_input", "give an entitySelector or a type (SERVICE, HOST, PROCESS_GROUP, ...)")
    name = text(name, "name", required=False)
    return join(
        f"type({quote(entity_type)})",
        f"entityName.contains({quote(name)})" if name else "",
        criterion("tag", [text(tag, "tag", required=False)]),
        criterion("mzName", [text(zone, "managementZone", required=False)]),
    )


def find_entities(ctx, entity_selector, entity_type, name, tag, zone, since, limit):
    limit = clamp(limit, 1, PAGE_SIZE, "limit")
    params = {
        "entitySelector": build_selector(entity_selector, entity_type, name, tag, zone),
        "fields": LIST_FIELDS,
        "from": timeframe(since, "from"),
        "pageSize": limit,
    }
    doc = client.get(ctx, "entities", params)
    rows = [compact(e) for e in doc.get("entities") or [] if isinstance(e, dict)]
    total = doc.get("totalCount") if isinstance(doc.get("totalCount"), int) else len(rows)
    return {"selector": params["entitySelector"], "total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def get_entity(ctx, entity_id):
    entity_id = text(entity_id, "entityId", limit=256)
    doc = client.get(ctx, f"entities/{client.segment(entity_id)}", {"fields": DETAIL_FIELDS})
    return compact(doc, detail=True)
