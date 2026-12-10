"""The alert.changed and alert.escalated polls: an updated-since read of alerts.status plus a small state.

StateChange is "an automatically maintained ObjectServer timestamp of the last insert or update of the alert
from any source" (IBM's alerts.status reference), so each poll reads only the rows whose StateChange is at
or after the previous poll's watermark minus `overlapSeconds`. The watermark is the newest StateChange read,
i.e. the ObjectServer's own clock, so runner clock skew opens no gap. That query cannot see two things: the
Severity an alert had before (an escalation) and a row that was deleted. So the cursor also keeps
`[Severity, Acknowledged, StateChange]` for each open alert the poll has seen, at most `maxTracked` (the
newest by Serial). Serial is the subject key: it is unique per row of one ObjectServer, and a row deleted and
raised again gets a new one.

Transitions, per row read (resolution rows, Type 2 and 21, are skipped: GenericClear pairs and clears them):

    not tracked, Severity > 0     new          alert.changed: created
    tracked, Severity 0           cleared      alert.changed: closed
    tracked, Severity rose        escalated    alert.changed: updated; alert.escalated: created
    tracked, Severity fell        deescalated  alert.changed: updated
    tracked, Acknowledged flipped acknowledged / unacknowledged   alert.changed: updated
    tracked, gone from the table  deleted      alert.changed: deleted (checked with Serial IN (...))

Deduplication (Tally + 1, LastOccurrence) emits nothing. `version` is `<StateChange:010>.<Tally:08>`, which
only grows for one row; a delete uses the poll time and 99999999. With no cursor the poll reads the open
alerts (Severity > 0) to seed its state, emits nothing and returns, so a new subscription starts from now.
"""

import json

from . import client
from .alerts import EVENT_COLUMNS, TABLE, compact, is_resolution
from .errors import RwError
from .util import as_int, conjoin, epoch, in_list, severity_name, split

CURSOR_VERSION = 1
MAX_EVENTS = 500
EXISTS_BATCH = 200
SEED_COLUMNS = ("Serial", "Severity", "Acknowledged", "StateChange", "Type")
ORDER = "StateChange ASC, Serial ASC"
# matchFields a poll may narrow its read by: columns that do not change during an alert's life. Never
# Severity: an alert escalating into a severity filter would look new, depending on what other
# subscriptions ask for; the platform matches severity after the poll.
PUSHDOWN = {"node": "Node", "alertGroup": "AlertGroup", "manager": "Manager", "location": "Location",
            "service": "Service"}
MATCH = {"node": "node", "alertGroup": "alertGroup", "manager": "manager", "location": "location",
         "service": "service"}


# --- cursor -------------------------------------------------------------------------------


def parse_cursor(cursor):
    """(watermark, {serial: [severity, acknowledged, stateChange]}) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        if not isinstance(state, dict) or state.get("v") != CURSOR_VERSION:
            raise ValueError
        at = int(state["at"])
        tracked = {}
        for serial, entry in (state.get("o") or {}).items():
            sev, ack, changed = (int(x) for x in entry)
            tracked[int(serial)] = [sev, ack, changed]
        if at < 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RwError("invalid_input", "cursor is not a Netcool alert poll cursor") from None
    return at, tracked


def make_cursor(at, tracked, max_tracked):
    """The next cursor. Over `max_tracked` open alerts, the newest Serials are kept: a dropped alert that
    changes later is seen as new (alert.changed: created again)."""
    serials = sorted(tracked)[-int(max_tracked):] if max_tracked > 0 else []
    body = {"v": CURSOR_VERSION, "at": int(at), "o": {str(s): tracked[s] for s in serials}}
    return json.dumps(body, separators=(",", ":"))


def pushdown(filter_):
    """A WHERE clause from the subscriptions' filter hint; unknown names (and severity) are ignored."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    return conjoin(*(in_list(col, split(filter_.get(name) or [])) for name, col in PUSHDOWN.items()))


# --- transitions --------------------------------------------------------------------------


def classify(before, sev, ack):
    if before is None:
        return "new" if sev > 0 else None
    if sev <= 0:
        return "cleared"
    if sev > before[0]:
        return "escalated"
    if sev < before[0]:
        return "deescalated"
    if ack != before[1]:
        return "acknowledged" if ack == 1 else "unacknowledged"
    return None


KINDS = {
    "changed": {
        "new": "created",
        "escalated": "updated",
        "deescalated": "updated",
        "acknowledged": "updated",
        "unacknowledged": "updated",
        "cleared": "closed",
        "deleted": "deleted",
    },
    "escalated": {"escalated": "created"},
}


def version(state_change, tally):
    return f"{max(int(state_change), 0):010d}.{max(int(tally), 0):08d}"


def envelope(payload, kind, version_):
    subject = {"type": "alert", "key": str(payload["serial"]), "state": payload.get("severityName") or ""}
    if payload.get("identifier"):
        subject["external_id"] = payload["identifier"][:255]
    if payload.get("summary"):
        subject["title"] = payload["summary"][:512]
    if payload["change"]["what"] == "deleted":
        subject["state"] = "Deleted"
    match = {}
    if payload.get("severity") is not None:
        match["severity"] = payload["severity"]
    for name, key in MATCH.items():
        if payload.get(key):
            match[name] = payload[key]
    return {"subject": subject, "kind": kind, "self": False, "version": version_, "match": match, "payload": payload}


def row_event(mode, what, row, before):
    kind = KINDS[mode].get(what)
    if kind is None:
        return None
    payload = compact(row)
    payload["change"] = {
        "what": what,
        "previousSeverity": before[0] if before else None,
        "previousAcknowledged": (before[1] == 1) if before else None,
    }
    return envelope(payload, kind, version(as_int(row.get("StateChange")), as_int(row.get("Tally"))))


def deleted_event(serial, before, now_s):
    payload = {
        "serial": serial,
        "severity": before[0],
        "severityName": severity_name(before[0]),
        "change": {"what": "deleted", "previousSeverity": before[0], "previousAcknowledged": before[1] == 1},
    }
    return envelope(payload, "deleted", f"{max(now_s, before[2]):010d}.99999999")


# --- the poll -------------------------------------------------------------------------------


def seed(ctx, filter_, overlap, max_tracked):
    """The first run: the open alerts in scope become the state; nothing is emitted."""
    clause = conjoin("Severity > 0", pushdown(filter_))
    rowset = client.table(ctx, TABLE, filter=clause, collist=SEED_COLUMNS, orderby="Serial ASC")
    tracked = {}
    for row in rowset["rows"]:
        if not isinstance(row, dict) or row.get("Serial") is None or is_resolution(row):
            continue
        tracked[as_int(row["Serial"])] = [
            as_int(row.get("Severity")), as_int(row.get("Acknowledged")), as_int(row.get("StateChange"))
        ]
    at = max((entry[2] for entry in tracked.values()), default=0) or epoch(ctx.now()) - int(overlap)
    return make_cursor(at, tracked, max_tracked)


def _existing(ctx, serials):
    """The Serials of `serials` still in alerts.status, read EXISTS_BATCH at a time."""
    found = set()
    ordered = sorted(serials)
    for start in range(0, len(ordered), EXISTS_BATCH):
        batch = ordered[start : start + EXISTS_BATCH]
        clause = f"Serial IN ({', '.join(str(s) for s in batch)})"
        rowset = client.table(ctx, TABLE, filter=clause, collist=["Serial"], orderby="Serial ASC")
        found.update(as_int(r.get("Serial")) for r in rowset["rows"] if isinstance(r, dict))
    return found


def poll(ctx, mode, cursor, filter_, overlap, max_tracked):
    """(events oldest first, next cursor) for `mode` "changed" (alert.changed) or "escalated"
    (alert.escalated)."""
    if mode not in KINDS:
        raise RwError("internal", f"unknown poll mode {mode!r}")
    if not cursor:
        return [], seed(ctx, filter_, overlap, max_tracked)
    at, tracked = parse_cursor(cursor)
    since = max(at - int(overlap), 0)
    clause = conjoin(f"StateChange >= {since}", pushdown(filter_))
    rowset = client.table(ctx, TABLE, filter=clause, collist=EVENT_COLUMNS, orderby=ORDER)
    rows = [r for r in rowset["rows"] if isinstance(r, dict) and r.get("Serial") is not None]
    rows.sort(key=lambda r: (as_int(r.get("StateChange")), as_int(r.get("Serial"))))

    events, seen, new_at, cut = [], set(), at, False
    for row in rows:
        serial = as_int(row["Serial"])
        changed = as_int(row.get("StateChange"))
        if is_resolution(row):
            seen.add(serial)
            new_at = max(new_at, changed)
            continue
        sev, ack = as_int(row.get("Severity")), as_int(row.get("Acknowledged"))
        before = tracked.get(serial)
        what = classify(before, sev, ack)
        event = row_event(mode, what, row, before) if what else None
        if event is not None and len(events) >= MAX_EVENTS:
            cut = True  # leave this row and the rest for the next run: state and watermark stop here
            break
        seen.add(serial)
        new_at = max(new_at, changed)
        if what == "cleared":
            tracked.pop(serial, None)
        elif sev > 0:
            tracked[serial] = [sev, ack, changed]
        if event is not None:
            events.append(event)

    if mode == "changed" and not cut:
        candidates = [s for s in tracked if s not in seen]
        if candidates:
            still = _existing(ctx, candidates)
            now_s = epoch(ctx.now())
            for serial in sorted(candidates):
                if serial in still or len(events) >= MAX_EVENTS:
                    continue
                events.append(deleted_event(serial, tracked.pop(serial), now_s))
    return events, make_cursor(new_at, tracked, max_tracked)
