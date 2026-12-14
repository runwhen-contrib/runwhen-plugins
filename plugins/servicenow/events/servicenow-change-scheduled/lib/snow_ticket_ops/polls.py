"""The three polls: incidents assigned to a group, incidents past an SLA threshold, changes starting soon."""

from datetime import timedelta

from . import client
from .reads import EVENT_JOURNAL
from .records import (
    INCIDENT_FIELDS,
    check_cursor,
    display,
    fetch_journal,
    incident_event,
    is_terminal,
    moment,
    payload,
    principal,
    stamp,
    value,
    version,
)

CHANGE_WINDOW = timedelta(hours=2)
SLA_FIELDS = [
    "sys_id",
    "task",
    "sla",
    "percentage",
    "sys_updated_on",
    "sys_updated_by",
    "sys_mod_count",
]
CHANGE_FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "state",
    "type",
    "assignment_group",
    "cmdb_ci",
    "start_date",
    "end_date",
    "sys_updated_on",
    "sys_updated_by",
    "sys_mod_count",
]
ID_CHUNK = 100


def _incident_payloads(ctx, rows):
    """{sys_id: payload} for incident records, with their newest journal entries."""
    ids = [value(r, "sys_id") for r in rows]
    journal = fetch_journal(ctx, ids, EVENT_JOURNAL)
    return {i: payload(r, journal[i]) for i, r in zip(ids, rows, strict=True)}


def poll_assigned(ctx, cursor, max_pages, who=""):
    """(envelopes oldest first, next cursor). Incidents with an assignment group updated at or after
    the cursor, `created` or, in a terminal state, `closed`. With no cursor it reads nothing and
    returns the current time. When maxPages cuts the run short, the incidents that share the
    newest update time read are held back to the next run (unless every one shares it), so
    nothing newer than the cursor is skipped."""
    now = ctx.now()
    if not cursor:
        return [], stamp(now)
    check_cursor(cursor)
    query = (
        f"assignment_groupISNOTEMPTY^sys_updated_on>={cursor}^ORDERBYsys_updated_on^ORDERBYsys_id"
    )
    rows = client.paged(ctx, "incident", query, INCIDENT_FIELDS, max_pages)
    if not rows:
        return [], cursor
    if len(rows) >= max_pages * client.PAGE_SIZE:
        newest = value(rows[-1], "sys_updated_on")
        rows = [r for r in rows if value(r, "sys_updated_on") != newest] or rows
    docs = _incident_payloads(ctx, rows)
    me = principal(who)
    events = []
    for row in rows:
        doc = docs[value(row, "sys_id")]
        kind = "closed" if is_terminal(doc["state"]) else "created"
        events.append(incident_event(doc, kind, me, instance=getattr(getattr(ctx, "settings", None), "instance", "")))
    return events, value(rows[-1], "sys_updated_on")


def poll_sla_warnings(ctx, cursor, max_pages, threshold, who=""):
    """(envelopes oldest first, next cursor). One `updated` event per incident that has an active
    SLA at or past `threshold` percent, updated at or after the cursor; the payload is the incident plus
    elapsed_pct and sla_name."""
    now = ctx.now()
    if not cursor:
        return [], stamp(now)
    check_cursor(cursor)
    query = (
        f"active=true^percentage>={threshold}^sys_updated_on>={cursor}"
        "^ORDERBYsys_updated_on^ORDERBYsys_id"
    )
    slas = client.paged(ctx, "task_sla", query, SLA_FIELDS, max_pages)
    if not slas:
        return [], cursor
    best = {}
    for sla in slas:
        task = value(sla, "task")
        if task and (task not in best or float(value(sla, "percentage") or 0) >= best[task][0]):
            best[task] = (float(value(sla, "percentage") or 0), sla)
    ids = list(best)
    incidents = []
    for start in range(0, len(ids), ID_CHUNK):
        chunk = ",".join(ids[start : start + ID_CHUNK])
        incidents += client.paged(ctx, "incident", f"sys_idIN{chunk}", INCIDENT_FIELDS, 1)
    docs = _incident_payloads(ctx, incidents)
    me = principal(who)
    events = []
    for _, sla in sorted(
        best.values(), key=lambda p: (value(p[1], "sys_updated_on"), value(p[1], "sys_id"))
    ):
        doc = docs.get(value(sla, "task"))
        if doc is None:  # an SLA of a task that is not an incident
            continue
        pct = float(value(sla, "percentage") or 0)
        event = incident_event(
            doc,
            "updated",
            me,
            version(value(sla, "sys_updated_on"), value(sla, "sys_mod_count") or 0),
            {"elapsed_pct": int(pct) if pct == int(pct) else pct, "sla_name": display(sla, "sla")},
            instance=getattr(getattr(ctx, "settings", None), "instance", ""),
        )
        event["self"] = bool(me) and value(sla, "sys_updated_by") == me
        events.append(event)
    return events, value(slas[-1], "sys_updated_on")


def poll_scheduled_changes(ctx, cursor, max_pages, who=""):
    """(envelopes by start date, next cursor). Changes whose start date is within the next two
    hours and that either entered that window since the cursor or changed since it. With no cursor
    it reads nothing and returns the current time. The next cursor is always now."""
    now = ctx.now()
    if not cursor:
        return [], stamp(now)
    check_cursor(cursor)
    query = (
        f"start_date>{stamp(now)}^start_date<={stamp(now + CHANGE_WINDOW)}"
        "^ORDERBYstart_date^ORDERBYsys_id"
    )
    rows = client.paged(ctx, "change_request", query, CHANGE_FIELDS, max_pages)
    entered_after = stamp(moment(cursor) + CHANGE_WINDOW)
    me = principal(who)
    events = []
    for row in rows:
        entered = value(row, "start_date") > entered_after
        if not entered and value(row, "sys_updated_on") < cursor:
            continue
        ci = value(row, "cmdb_ci")
        doc = {
            "sys_id": value(row, "sys_id"),
            "number": value(row, "number"),
            "short_description": value(row, "short_description"),
            "state": display(row, "state"),
            "type": value(row, "type"),
            "assignment_group": display(row, "assignment_group"),
            "cmdb_ci": {"sys_id": ci, "name": display(row, "cmdb_ci")} if ci else None,
            "start_date": value(row, "start_date"),
            "end_date": value(row, "end_date"),
            "sys_updated_on": value(row, "sys_updated_on"),
            "sys_updated_by": value(row, "sys_updated_by"),
        }
        events.append(
            {
                "subject": {
                    "type": "change",
                    "key": doc["sys_id"],
                    "external_id": doc["number"],
                    "title": doc["short_description"][:512],
                    "state": doc["state"],
                },
                "kind": "created" if entered else "updated",
                "self": bool(me) and doc["sys_updated_by"] == me,
                "version": version(doc["sys_updated_on"], value(row, "sys_mod_count") or 0),
                "match": {"assignment_group": doc["assignment_group"], "type": doc["type"]},
                "payload": doc,
            }
        )
    return events, stamp(now)
