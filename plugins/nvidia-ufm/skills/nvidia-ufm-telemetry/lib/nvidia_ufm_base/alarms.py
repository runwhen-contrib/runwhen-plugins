"""Alarms (UFM's open conditions) and the alarm.changed event.

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/alarms-rest-api

An alarm stays in GET app/alarms while its condition holds; a repeat of the same event on the same
object raises its event_count instead of opening a second alarm, and the alarm leaves the list when
UFM clears it (or someone removes the device's alarms). The list is not paged, so an alarm missing
from it has cleared.
"""

import json

from . import client
from .errors import RwError
from .util import as_int, at_least, bounded, count_by, na, severity, severity_rank, stamp, system_of_path, text, ufm_time

CURSOR_VERSION = 1
MAX_OPEN_IDS = 500
MAX_EVENTS = 500
MATCH = (
    ("severity", "severity"),
    ("objectType", "objectType"),
    ("objectName", "objectName"),
    ("systemName", "systemName"),
    ("alarmName", "name"),
    ("eventType", "eventType"),
)


def compact(alarm):
    event_type = alarm.get("event_type", alarm.get("event_type_id"))
    counter = alarm.get("counter")
    count = as_int(alarm.get("event_count"))
    if count is None and isinstance(counter, int) and not isinstance(counter, bool):
        count = counter
    counter_name = na(counter) if isinstance(counter, str) else None
    path = na(alarm.get("object_path"))
    return {
        "id": "" if alarm.get("id") is None else str(alarm.get("id")),
        "name": str(alarm.get("name") or ""),
        "description": na(alarm.get("description")),
        "reason": na(alarm.get("reason")),
        "severity": na(alarm.get("severity")) or "",
        "objectType": na(alarm.get("type")),
        "objectName": na(alarm.get("object_name")),
        "objectPath": path,
        "systemName": system_of_path(path),
        "eventType": None if na(event_type) is None else str(event_type),
        "eventCount": count,
        "counterName": counter_name,
        "timestamp": ufm_time(alarm.get("timestamp")),
        "lastTimestamp": ufm_time(alarm.get("last_timestamp")),
        "duration": na(alarm.get("duration")),
    }


def _order(alarm):
    return (-severity_rank(alarm["severity"]), alarm["lastTimestamp"] or alarm["timestamp"] or "", alarm["id"])


def list_alarms(ctx, min_severity, device, object_type, max_items):
    floor = severity(min_severity, "minSeverity")
    params = {"device_id": text(device, "device", required=False)}
    object_type = text(object_type, "objectType", required=False).lower()
    rows = [compact(a) for a in client.items(client.get(ctx, "app/alarms", params))]
    rows = [r for r in rows if at_least(r["severity"], floor)]
    if object_type:
        rows = [r for r in rows if (r["objectType"] or "").lower() == object_type]
    rows.sort(key=_order)
    out = bounded(rows, max_items)
    out["bySeverity"] = count_by(rows, "severity")
    out["byName"] = count_by(rows, "name")
    return out


def get_alarm(ctx, alarm_id):
    alarm_id = text(alarm_id, "alarm", limit=32)
    if not alarm_id.isdigit():
        raise RwError("invalid_input", f"alarm must be a UFM alarm id (a number); got {alarm_id!r}")
    found = client.one(client.get(ctx, f"app/alarms/{alarm_id}"))
    if not found:
        raise RwError("not_found", f"UFM returned no alarm {alarm_id}")
    return compact(found)


# --- the alarm.changed event ---------------------------------------------------------------


def envelope(payload, kind, version):
    """An rw.events.v1 envelope. `self` is false: this plugin never writes to UFM, so no alarm
    change can be its own."""
    where = payload.get("objectPath") or payload.get("objectName") or ""
    title = payload.get("name") or f"alarm {payload['id']}"
    subject = {
        "type": "alarm",
        "key": payload["id"],
        "external_id": payload["id"],
        "title": (f"{title}: {where}" if where else title)[:512],
        "state": payload["state"],
    }
    match = {}
    for field, key in MATCH:
        if payload.get(key):
            match[field] = payload[key]
    return {"subject": subject, "kind": kind, "self": False, "version": version, "match": match, "payload": payload}


def parse_cursor(cursor):
    """(poll time ms, {alarm id: event count}) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        at = int(state["at"])
        known = {str(k): int(v) for k, v in (state.get("open") or {}).items()}
        if state.get("v") != CURSOR_VERSION or at <= 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RwError("invalid_input", "cursor is not an alarm.changed cursor") from None
    return at, known


def make_cursor(at_ms, known):
    ids = sorted(known, key=lambda i: (len(i), i), reverse=True)[:MAX_OPEN_IDS]
    return json.dumps({"v": CURSOR_VERSION, "at": at_ms, "open": {i: known[i] for i in ids}}, separators=(",", ":"))


def _millis(moment):
    return int(moment.timestamp() * 1000)


def poll(ctx, cursor):
    """(events oldest first, next cursor).

    With no cursor: read the open alarms and remember them, emit nothing, so a new subscription
    starts from the present. Otherwise diff the open alarms against the cursor: `created` for an
    alarm the last poll did not see (version: its last occurrence and event count), `updated` for a
    known alarm whose event count grew (the event happened again: another link flap), `closed`
    for a known alarm that left the list (UFM cleared it). At most 500 events a run; what is cut
    stays out of the cursor, so the next run emits it."""
    now = ctx.now()
    before = parse_cursor(cursor)[1] if cursor else None
    current = {}
    for alarm in client.items(client.get(ctx, "app/alarms")):
        row = compact(alarm)
        if row["id"]:
            current[row["id"]] = row
    if before is None:
        return [], make_cursor(_millis(now), {i: a["eventCount"] or 1 for i, a in current.items()})

    pending = []
    for alarm_id, row in current.items():
        count = row["eventCount"] or 1
        at = row["lastTimestamp"] or row["timestamp"] or stamp(now)
        payload = dict(row, state="open")
        if alarm_id not in before:
            pending.append((f"{at}#{count:06d}", alarm_id, "created", payload, count))
        elif count > before[alarm_id]:
            pending.append((f"{at}#{count:06d}", alarm_id, "updated", payload, count))
    for alarm_id, count in before.items():
        if alarm_id not in current:
            payload = {"id": alarm_id, "state": "cleared", "eventCount": count}
            pending.append((f"{stamp(now)}#cleared", alarm_id, "closed", payload, None))
    pending.sort(key=lambda p: (p[0], p[1]))

    emitted, known = pending[:MAX_EVENTS], dict(before)
    for version, alarm_id, kind, payload, count in emitted:
        if kind == "closed":
            known.pop(alarm_id, None)
        else:
            known[alarm_id] = count
    events = [envelope(payload, kind, version) for version, _, kind, payload, _ in emitted]
    return events, make_cursor(_millis(now), known)
