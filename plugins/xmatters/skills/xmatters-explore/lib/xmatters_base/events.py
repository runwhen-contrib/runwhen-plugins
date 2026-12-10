"""xMatters events (called alerts in the web UI): list, get, who was notified, and the alert.changed event.

https://help.xmatters.com/xmapi/#events
"""

import json

from . import client
from .errors import RwError
from .util import choices, clamp, data_of, full_name, parse_iso, ref_name, split, stamp, text, when

STATUSES = ("ACTIVE", "SUSPENDED", "TERMINATED")
OPEN = ("ACTIVE", "SUSPENDED")
CLOSED = ("TERMINATED", "TERMINATED_EXTERNAL")
PRIORITIES = ("HIGH", "MEDIUM", "LOW")
DELIVERY_STATUSES = ("RESPONDED", "DELIVERED", "PENDING", "FAILED")
LIST_EMBED = ["properties", "targetedRecipients"]
DETAIL_EMBED = ["properties", "recipients", "responseOptions", "annotations"]
MAX_PROPERTIES = 100
MAX_VALUE = 1000
MAX_LIST = 1000


def _property_value(value):
    if isinstance(value, str):
        return value if len(value) <= MAX_VALUE else value[: MAX_VALUE - 3] + "..."
    if isinstance(value, list):
        return [_property_value(v) for v in value[:50]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _property_value(json.dumps(value, separators=(",", ":"), sort_keys=True))


def _properties(props):
    if not isinstance(props, dict):
        return {}
    keys = sorted(props)[:MAX_PROPERTIES]
    return {str(k): _property_value(props[k]) for k in keys}


def _recipient(ref):
    return {"targetName": ref_name(ref), "recipientType": str(ref.get("recipientType") or ""), "id": str(ref.get("id") or "")}


def _incident(value):
    if isinstance(value, dict):
        return str(value.get("incidentIdentifier") or value.get("id") or "") or None
    return str(value) if value else None


def _ref(value):
    if not isinstance(value, dict):
        return None
    return {"id": str(value.get("id") or ""), "name": ref_name(value)}


def compact(event):
    """The event as tasks and alert.changed return it: what an engineer reads, flat where possible."""
    targeted = [_recipient(r) for r in data_of(event.get("targetedRecipients"))]
    return {
        "id": str(event.get("id") or ""),
        "eventId": str(event.get("eventId") or ""),
        "name": str(event.get("name") or ""),
        "status": str(event.get("status") or ""),
        "priority": str(event.get("priority") or ""),
        "eventType": str(event.get("eventType") or ""),
        "created": event.get("created"),
        "terminated": event.get("terminated"),
        "form": _ref(event.get("form")),
        "plan": _ref(event.get("plan")),
        "submitter": ref_name(event.get("submitter")),
        "incident": _incident(event.get("incident")),
        "requestId": event.get("requestId"),
        "properties": _properties(event.get("properties")),
        "targetedRecipients": targeted,
        "targetedGroups": [r["targetName"] for r in targeted if r["recipientType"] == "GROUP" and r["targetName"]],
    }


def detailed(event):
    """compact() plus resolved recipients, response options and annotations (comments)."""
    out = compact(event)
    out["recipients"] = [_recipient(r) for r in data_of(event.get("recipients"))]
    out["responseOptions"] = [
        {
            "number": r.get("number"),
            "text": str(r.get("text") or ""),
            "description": str(r.get("description") or ""),
            "action": str(r.get("action") or ""),
        }
        for r in data_of(event.get("responseOptions"))
    ]
    out["annotations"] = [
        {"author": ref_name(a.get("author")), "comment": str(a.get("comment") or ""), "created": a.get("created")}
        for a in data_of(event.get("annotations"))
    ]
    return out


def query(status="", priority="", form="", plan="", group="", submitter="", search="", prop="", since="", until="", now=None):
    """GET /events query parameters from task inputs (validated)."""
    params = {
        "status": choices(status, STATUSES, "status"),
        "priority": choices(priority, PRIORITIES, "priority"),
        "form": split(form),
        "plan": split(plan),
        "targetedRecipients": split(group),
        "submitter": text(submitter, "submitter", required=False, limit=200),
        "search": text(search, "search", required=False, limit=200),
        "from": when(since, "since", now),
        "to": when(until, "until", now),
    }
    prop = text(prop, "property", required=False, limit=500)
    if prop:
        name, sep, value = prop.partition("=")
        if not sep or not name.strip():
            raise RwError("invalid_input", "property must be name=value, e.g. failedServers=usapp02")
        params["propertyName"] = name.strip()
        params["propertyValue"] = value.strip()
        params["propertyValueOperator"] = "EQUALS"
    if params["search"] and len(params["search"]) < 2:
        raise RwError("invalid_input", "search must have at least two characters")
    return params


def list_events(ctx, status, priority, form, plan, group, submitter, search, prop, since, until, limit):
    """Events newest first, at most `limit`."""
    limit = clamp(limit, 1, MAX_LIST, "limit")
    params = query(status, priority, form, plan, group, submitter, search, prop, since, until, ctx.now())
    params.update({"embed": LIST_EMBED, "sortBy": "START_TIME", "sortOrder": "DESCENDING", "offset": 0, "limit": limit})
    doc = client.get(ctx, "events", params)
    rows = [compact(e) for e in doc.get("data") or [] if isinstance(e, dict)]
    total = doc.get("total") if isinstance(doc.get("total"), int) else len(rows)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def event_id(value):
    """An event's UUID or its number (41526556), as a path segment."""
    value = text(value, "event", limit=64)
    if not all(c.isalnum() or c == "-" for c in value):
        raise RwError("invalid_input", f"event must be an event UUID or number, got {value!r}")
    return value


def get_event(ctx, event):
    doc = client.get(ctx, f"events/{client.segment(event_id(event))}", {"embed": DETAIL_EMBED})
    return detailed(doc)


def _delivery(row):
    response = row.get("response") if isinstance(row.get("response"), dict) else None
    notifications = []
    for n in data_of(row.get("notifications")):
        recipient = n.get("recipient") if isinstance(n.get("recipient"), dict) else {}
        notifications.append(
            {
                "device": ref_name(recipient),
                "deviceType": str(recipient.get("deviceType") or ""),
                "deliveryStatus": str(n.get("deliveryStatus") or ""),
                "deliveryAttempted": n.get("deliveryAttempted"),
                "delivered": n.get("delivered"),
                "responded": n.get("responded"),
            }
        )
    person = row.get("person") if isinstance(row.get("person"), dict) else {}
    return {
        "person": ref_name(person),
        "name": full_name(person),
        "deliveryStatus": str(row.get("deliveryStatus") or ""),
        "response": {"text": str(response.get("text") or ""), "received": response.get("received")} if response else None,
        "notifications": notifications,
    }


def list_deliveries(ctx, event, delivery_status, limit):
    """Who was notified of an event, on which devices, when, and what they answered.

    GET /events/{id}/user-deliveries reads historical data, so it needs `at` (now) and the
    ability.act.HistoricalDataAccess permission."""
    limit = clamp(limit, 1, MAX_LIST, "limit")
    params = {
        "at": stamp(ctx.now()),
        "deliveryStatus": choices(delivery_status, DELIVERY_STATUSES, "deliveryStatus"),
        "sortBy": "DELIVERY_DATE",
        "sortOrder": "ASCENDING",
        "offset": 0,
        "limit": limit,
    }
    doc = client.get(ctx, f"events/{client.segment(event_id(event))}/user-deliveries", params)
    rows = [_delivery(r) for r in doc.get("data") or [] if isinstance(r, dict)]
    total = doc.get("total") if isinstance(doc.get("total"), int) else len(rows)
    counts = {}
    for row in rows:
        counts[row["deliveryStatus"]] = counts.get(row["deliveryStatus"], 0) + 1
    return {"total": total, "omitted": max(total - len(rows), 0), "byStatus": counts, "items": rows}


# --- the alert.changed event --------------------------------------------------------------

CURSOR_VERSION = 1
MAX_OPEN_IDS = 700  # 36-character ids: keeps the cursor under 32 KiB


def envelope(payload, kind, version):
    """An rw.events.v1 envelope. `self` is false: this plugin never writes to xMatters."""
    subject = {
        "type": "alert",
        "key": payload["id"],
        "external_id": payload.get("eventId") or payload["id"],
        "title": (payload.get("name") or "")[:512],
        "state": payload.get("status") or "",
    }
    match = {}
    if payload.get("priority"):
        match["priority"] = payload["priority"]
    if (payload.get("form") or {}).get("name"):
        match["form"] = payload["form"]["name"]
    if (payload.get("plan") or {}).get("name"):
        match["plan"] = payload["plan"]["name"]
    if payload.get("submitter"):
        match["submitter"] = payload["submitter"]
    if "targetedGroups" in payload:
        match["group"] = payload["targetedGroups"]
    return {"subject": subject, "kind": kind, "self": False, "version": version, "match": match, "payload": payload}


def parse_cursor(cursor):
    """(poll time, open event ids) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        at = str(state["at"])
        opened = [str(i) for i in state.get("open") or []]
        if state.get("v") != CURSOR_VERSION or parse_iso(at) is None:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise RwError("invalid_input", "cursor is not an alert.changed cursor") from None
    return at, opened


def make_cursor(at, open_ids):
    ids = list(dict.fromkeys(open_ids))[:MAX_OPEN_IDS]
    return json.dumps({"v": CURSOR_VERSION, "at": at, "open": ids}, separators=(",", ":"))


def pushdown(filter_):
    """GET /events parameters from the subscriptions' filter hint (priority, form, plan, group);
    unknown names and values are ignored, the platform matches every event anyway."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    params = {}
    priority = [v.upper() for v in split(filter_.get("priority") or []) if v.upper() in PRIORITIES]
    if priority:
        params["priority"] = priority
    for name, param in (("form", "form"), ("plan", "plan"), ("group", "targetedRecipients")):
        values = split(filter_.get(name) or [])
        if values:
            params[param] = values
    return params


def _open_now(ctx, filter_, max_items):
    params = {"status": list(OPEN), "embed": LIST_EMBED, "sortBy": "START_TIME", "sortOrder": "ASCENDING"}
    params.update(pushdown(filter_))
    found, _, more = client.pages(ctx, "events", params, max_items)
    return [compact(e) for e in found if isinstance(e, dict) and e.get("id")], more


def _refetch(ctx, ident):
    """(kind, payload) for an event the last poll saw open that is no longer in the open list."""
    try:
        doc = client.get(ctx, f"events/{client.segment(ident)}", {"embed": ["properties", "recipients"], "targeted": True})
    except RwError as exc:
        if exc.code == "not_found":
            return "deleted", None
        raise
    payload = compact(doc)
    targeted = [_recipient(r) for r in data_of(doc.get("recipients"))]
    payload["targetedRecipients"] = targeted
    payload["targetedGroups"] = [r["targetName"] for r in targeted if r["recipientType"] == "GROUP" and r["targetName"]]
    if payload["status"] in CLOSED:
        return "closed", payload
    return None, payload


def poll(ctx, cursor, filter_, max_items, max_refetch):
    """(events oldest first, next cursor). A state diff: xMatters has no "updated since" query.

    With no cursor: read the events open now (ACTIVE or SUSPENDED), remember them, emit nothing,
    so a new subscription starts from the present. Otherwise read the open events again and emit
    `created` for one the last poll did not know (version: its created time). Each event the last
    poll saw open that is not open now is re-read (at most `max_refetch` per run): `closed` when it
    is TERMINATED (version: its terminated time), `deleted` when it is gone (version: this poll's
    time), and kept when it is still open but outside the filter."""
    now = stamp(ctx.now())
    before = parse_cursor(cursor)[1] if cursor else None
    current, more = _open_now(ctx, filter_, max_items)
    if before is None:
        return [], make_cursor(now, [e["id"] for e in current])

    known = set(before)
    seen = {e["id"] for e in current}
    events = [envelope(e, "created", e["created"] or now) for e in current if e["id"] not in known]

    keep = [e["id"] for e in current]
    gone = [i for i in before if i not in seen]
    if more:
        # The open list was cut short: an id not read may still be open, so keep it unchecked.
        keep += gone
        gone = []
    for index, ident in enumerate(gone):
        if index >= max_refetch:
            keep.append(ident)
            continue
        try:
            kind, payload = _refetch(ctx, ident)
        except RwError as exc:
            ctx.error(exc.code, f"re-reading event {ident} failed: {exc}", scope=ident)
            keep.append(ident)
            continue
        if kind == "closed":
            events.append(envelope(payload, "closed", payload["terminated"] or now))
        elif kind == "deleted":
            events.append(envelope({"id": ident, "status": "DELETED"}, "deleted", now))
        else:
            keep.append(ident)
    events.sort(key=lambda e: (e["version"] or "", e["subject"]["key"]))
    return events, make_cursor(now, keep)

