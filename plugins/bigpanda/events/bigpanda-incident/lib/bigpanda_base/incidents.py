"""Incidents API v2: search and get, with alerts expanded, and the compact incident tasks and events return.

https://api-docs.bigpanda.io/search-incidents-37770096e0 , https://docs.bigpanda.io/reference/retrieve-incident-by-id

Every read sends `expand=alerts`: what an agent needs (hosts, checks, sources, descriptions) is on the
alerts. BigPanda caps an expanded page at 10 incidents, which is also the default page size, so no task
sends `page_size`; a list pages with `page` up to its limit.
"""

from . import client
from .errors import RwError
from .util import clamp, iso, text, when

PAGE_SIZE = 10            # BigPanda's default page size, and the most an expanded page may hold
MAX_LIMIT = 100           # 10 pages at 5 requests per second
MAX_ALERTS_LIST = 20      # alerts kept per incident in a list
MAX_ALERTS_GET = 200      # alerts kept by get-incident
FOLDERS = ("active", "shared", "snoozed", "resolved", "unhandled", "maintenance")
SORTS = ("last_change", "start", "status", "alerts")
# Alert keys that are not tags (BigPanda's alert object); every other scalar key is an alert tag.
ALERT_FIELDS = {
    "id", "alert_id", "incident_id", "status", "severity", "active", "flapping", "start", "last_change",
    "changed_at", "updated_at", "end", "source_system", "primary_property", "secondary_property",
    "description", "tags", "environments", "maintenance", "is_active",
}


def _time(record, *keys):
    for key in keys:
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
    return None


def last_change(record):
    """Epoch seconds of the last change: `last_change` (the sort key), else `changed_at`, else `updated_at`."""
    return _time(record, "last_change", "changed_at", "updated_at") or _time(record, "start") or 0


def _scalar(value):
    return isinstance(value, (str, int, float, bool)) and not (isinstance(value, str) and not value.strip())


def alert_compact(alert):
    """An alert: status, times, source, its primary and secondary property values, description and tags."""
    primary = str(alert.get("primary_property") or "")
    secondary = str(alert.get("secondary_property") or "")
    tags = {}
    nested = alert.get("tags")
    if isinstance(nested, dict):
        tags.update({str(k): v for k, v in nested.items() if _scalar(v)})
    elif isinstance(nested, list):
        for tag in nested:
            if isinstance(tag, dict) and tag.get("name") and _scalar(tag.get("value")):
                tags[str(tag["name"])] = tag["value"]
    tags.update({str(k): v for k, v in alert.items() if k not in ALERT_FIELDS and _scalar(v)})
    out = {
        "id": str(alert.get("id") or alert.get("alert_id") or ""),
        "status": str(alert.get("status") or ""),
        "severity": str(alert.get("severity") or ""),
        "active": alert.get("active") if isinstance(alert.get("active"), bool) else None,
        "start": iso(_time(alert, "start")),
        "lastChange": iso(_time(alert, "last_change", "changed_at", "updated_at")),
        "end": iso(_time(alert, "end")),
        "sourceSystem": str(alert.get("source_system") or ""),
        "primaryProperty": primary,
        "primaryValue": str(tags.get(primary, "")) if primary else "",
        "secondaryProperty": secondary,
        "secondaryValue": str(tags.get(secondary, "")) if secondary else "",
        "description": str(alert.get("description") or ""),
        "tags": {k: (v if isinstance(v, (bool, int, float)) else str(v)) for k, v in sorted(tags.items())},
    }
    return out


def _tag_values(value):
    if isinstance(value, list):
        return [str(v) for v in value if _scalar(v)]
    return [str(value)] if _scalar(value) else []


def incident_tags(incident):
    """{tag_id: value or [values]} from incident_tags (Incidents v2) or tags (the integration reference)."""
    out = {}
    raw = incident.get("incident_tags")
    if not isinstance(raw, list):
        raw = incident.get("tags") if isinstance(incident.get("tags"), list) else []
    for tag in raw:
        if not isinstance(tag, dict):
            continue
        key = tag.get("tag_id") or tag.get("id") or tag.get("name")
        values = _tag_values(tag.get("tag_value", tag.get("value")))
        if key and values:
            out[str(key)] = values[0] if len(values) == 1 else values
    return out


def _distinct(values):
    out = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


def compact(incident, max_alerts=MAX_ALERTS_LIST):
    """The incident as tasks and events return it: what an engineer reads in the BigPanda console."""
    raw_alerts = [a for a in incident.get("alerts") or [] if isinstance(a, dict)]
    alerts = [alert_compact(a) for a in raw_alerts]
    tags = incident_tags(incident)
    hosts = _distinct(str(a["tags"].get("host", "")) for a in alerts)
    checks = _distinct(str(a["tags"].get("check", "")) for a in alerts)
    sources = _distinct(a["sourceSystem"] for a in alerts)
    first = alerts[0] if alerts else None
    if first and (first["primaryValue"] or first["secondaryValue"]):
        title = " - ".join(v for v in (first["primaryValue"], first["secondaryValue"]) if v)
        if len(alerts) > 1:
            title += f" (+{len(alerts) - 1} more alerts)"
    else:
        title = f"BigPanda incident {incident.get('id') or ''}".strip()
    lc = last_change(incident)
    out = {
        "id": str(incident.get("id") or ""),
        "title": title[:512],
        "status": str(incident.get("status") or ""),
        "severity": str(incident.get("severity") or ""),
        "active": bool(incident.get("active")) if isinstance(incident.get("active"), bool) else str(incident.get("status") or "").lower() != "ok",
        "flapping": bool(incident.get("flapping")),
        "start": iso(_time(incident, "start")),
        "lastChange": iso(lc) if lc else None,
        "end": iso(_time(incident, "end")),
        "environments": [str(e) for e in incident.get("environments") or [] if e],
        "folders": [str(f) for f in incident.get("folders") or [] if f],
        "incidentTags": tags,
        "aiRootCause": str(incident.get("ai_root_cause") or "") or None,
        "alertCount": len(raw_alerts),
        "hosts": hosts,
        "checks": checks,
        "sourceSystems": sources,
        "alerts": alerts[:max_alerts],
        "alertsOmitted": max(len(alerts) - max_alerts, 0),
    }
    return out


def page_items(doc):
    """(items, total) of a search answer: {"total", "items"}, {"incidents": [...]}, or a bare list."""
    if isinstance(doc, list):
        return [i for i in doc if isinstance(i, dict)], None
    if isinstance(doc, dict):
        for key in ("items", "incidents", "data"):
            if isinstance(doc.get(key), list):
                total = doc.get("total", doc.get("totalCount"))
                return [i for i in doc[key] if isinstance(i, dict)], total if isinstance(total, int) else None
    raise RwError("internal", "BigPanda's incident search answer has no list of incidents")


def search_params(query="", folder="", since=None, until=None, sort_by="", page=1):
    """Query parameters of one expanded search page; defaults (page 1, sort last_change) are left out."""
    params = {}
    if query:
        params["query"] = query
    if folder:
        params["folder"] = folder
    if since is not None:
        params["from"] = since
    if until is not None:
        params["to"] = until
    if sort_by and sort_by != "last_change":
        params["sort_by"] = sort_by
    if page > 1:
        params["page"] = page
    params["expand"] = "alerts"
    return params


def search(ctx, environment, params, limit):
    """(raw incidents, total or None, more): pages of 10 until `limit` incidents, a short page, or the total."""
    path = f"environments/{client.environment_segment(environment)}/incidents"
    found, total, page = [], None, 1
    while len(found) < limit:
        doc = client.get(ctx, path, dict(params, **({"page": page} if page > 1 else {})))
        batch, page_total = page_items(doc)
        if total is None:
            total = page_total
        found.extend(batch)
        if len(batch) < PAGE_SIZE or (total is not None and page * PAGE_SIZE >= total):
            return found[:limit], total, False
        page += 1
    more = total is None or total > len(found)
    return found[:limit], total, more


def list_incidents(ctx, environment, query, folder, since, until, sort_by, limit):
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    query = text(query, "query", required=False, limit=2000)
    folder = text(folder, "folder", required=False).lower()
    if folder and folder not in FOLDERS:
        raise RwError("invalid_input", f"folder must be one of {', '.join(FOLDERS)} or empty, got {folder!r}")
    sort_by = text(sort_by, "sortBy", required=False) or "last_change"
    if sort_by not in SORTS:
        raise RwError("invalid_input", f"sortBy must be one of {', '.join(SORTS)}, got {sort_by!r}")
    now = ctx.now()
    params = search_params(query, folder, when(since, "since", now), when(until, "until", now), sort_by)
    found, total, more = search(ctx, environment, params, limit)
    rows = [compact(i) for i in found if i.get("id")]
    if total is None:
        total = len(rows) + (1 if more else 0)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows}


def get_incident(ctx, incident, environment=""):
    incident_id = client.segment(text(incident, "incident", limit=128), "incident")
    path = f"environments/{client.environment_segment(environment)}/incidents/{incident_id}"
    doc = client.get(ctx, path, {"expand": "alerts"})
    if not isinstance(doc, dict) or not doc.get("id"):
        raise RwError("internal", "BigPanda's incident answer has no id")
    return compact(doc, MAX_ALERTS_GET)
