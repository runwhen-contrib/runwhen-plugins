"""Events v2: list events by selector and timeframe, read one.

https://docs.dynatrace.com/docs/dynatrace-api/environment-api/events-v2
"""

from . import client
from .errors import RwError
from .util import clamp, criterion, entity_ref, iso, join, tag_strings, text, timeframe, zone_names

PAGE_SIZE = 1000  # the API's maximum
STATUSES = ("OPEN", "CLOSED")
MAX_PROPERTIES = 30


def compact(event):
    props = {}
    for prop in event.get("properties") or []:
        if isinstance(prop, dict) and prop.get("key") and len(props) < MAX_PROPERTIES:
            props[prop["key"]] = prop.get("value")
    return {
        "eventId": event.get("eventId") or "",
        "eventType": event.get("eventType") or "",
        "title": event.get("title") or "",
        "status": event.get("status") or "",
        "startTime": iso(event.get("startTime")),
        "endTime": iso(event.get("endTime")),
        "entity": entity_ref(event.get("entityId")),
        "properties": props,
        "problemIds": [c for c in event.get("correlationIds") or [] if isinstance(c, str)],
        "managementZones": zone_names(event.get("managementZones")),
        "tags": tag_strings(event.get("entityTags")),
        "underMaintenance": bool(event.get("underMaintenance")),
    }


def list_events(ctx, event_type, status, event_selector, entity_selector, since, until, limit):
    limit = clamp(limit, 1, PAGE_SIZE, "limit")
    status = text(status, "status", required=False).upper()
    if status and status not in STATUSES:
        raise RwError("invalid_input", f"status must be OPEN, CLOSED or empty, got {status!r}")
    types = [t.strip() for t in text(event_type, "eventType", required=False).split(",") if t.strip()]
    params = {
        "from": timeframe(since, "from") or "now-24h",
        "to": timeframe(until, "to"),
        "eventSelector": join(
            criterion("eventType", types),
            f'status("{status}")' if status else "",
            text(event_selector, "eventSelector", required=False),
        ),
        "entitySelector": text(entity_selector, "entitySelector", required=False),
        "pageSize": limit,
    }
    doc = client.get(ctx, "events", params)
    rows = [compact(e) for e in doc.get("events") or [] if isinstance(e, dict)]
    rows.sort(key=lambda e: (e["startTime"] or "", e["eventId"]), reverse=True)
    total = doc.get("totalCount") if isinstance(doc.get("totalCount"), int) else len(rows)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def get_event(ctx, event_id):
    event_id = text(event_id, "eventId", limit=256)
    return compact(client.get(ctx, f"events/{client.segment(event_id)}"))
