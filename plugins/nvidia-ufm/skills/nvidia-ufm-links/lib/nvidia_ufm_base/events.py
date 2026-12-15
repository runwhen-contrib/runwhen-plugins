"""The UFM event log: recent fabric events (link down and up, BER, module and SM events, reports).

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/events-rest-api

GET app/events filters by severity, object_name, type and category on the server; it has no time
filter and no limit, so the time window and the bound are applied here, newest first.
"""

from . import client
from .util import bounded, count_by, na, severity, severity_rank, since_cutoff, system_of_path, text, ufm_time


def compact(event):
    event_type = event.get("event_type", event.get("event_type_id"))
    path = na(event.get("object_path"))
    return {
        "id": "" if event.get("id") is None else str(event.get("id")),
        "name": str(event.get("name") or ""),
        "severity": na(event.get("severity")) or "",
        "category": na(event.get("category")),
        "objectType": na(event.get("type")),
        "objectName": na(event.get("object_name")),
        "objectPath": path,
        "systemName": system_of_path(path),
        "eventType": None if na(event_type) is None else str(event_type),
        "description": na(event.get("description")),
        "counter": na(event.get("counter")) if isinstance(event.get("counter"), str) else None,
        "timestamp": ufm_time(event.get("timestamp")),
    }


def _id_order(value):
    return (len(value), value)


def list_events(ctx, event_severity, min_severity, object_name, object_type, category, since, max_items):
    params = {
        "severity": severity(event_severity, "severity"),
        "object_name": text(object_name, "objectName", required=False),
        "type": text(object_type, "objectType", required=False),
        "category": text(category, "category", required=False),
    }
    floor = severity(min_severity, "minSeverity")
    cutoff = since_cutoff(since, ctx.now())
    rows = [compact(e) for e in client.items(client.get(ctx, "app/events", params))]
    if cutoff:
        rows = [r for r in rows if r["timestamp"] and r["timestamp"] >= cutoff]
    if floor:
        rows = [r for r in rows if severity_rank(r["severity"]) >= severity_rank(floor)]
    rows.sort(key=lambda r: (r["timestamp"] or "", _id_order(r["id"])), reverse=True)
    out = bounded(rows, max_items)
    out["since"] = cutoff
    out["bySeverity"] = count_by(rows, "severity")
    out["byName"] = count_by(rows, "name")
    return out
