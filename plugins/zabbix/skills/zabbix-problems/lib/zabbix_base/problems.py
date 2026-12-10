"""Problems and events: list-problems, get-problem, list-events, and the problem.changed poll.

A Zabbix problem is a PROBLEM event (value 1) of a trigger that is not resolved yet; its eventid
never changes, and a recovery (OK, value 0) event resolves it (r_eventid, r_clock). problem.get
returns the unresolved problems, plus with `recent` those resolved within the frontend's "Display
OK triggers for" period. event.get returns every event still in the database.
problem.get does not return hosts: they come from the trigger (trigger.get selectHosts), and the
host groups from host.get.

https://www.zabbix.com/documentation/6.4/en/manual/api/reference/problem/get
https://www.zabbix.com/documentation/6.4/en/manual/api/reference/event/get
"""

import json

from . import client
from .errors import RwError
from .hosts import resolve_filters
from .util import (
    VALUE_TYPES,
    at_least,
    clamp,
    flag,
    iso,
    is_id,
    number,
    severities,
    severity_name,
    tag_filters,
    tag_list,
    tag_strings,
    text,
    when,
)

PROBLEM_FIELDS = ["eventid", "objectid", "clock", "r_eventid", "r_clock", "name", "severity",
                  "acknowledged", "suppressed", "opdata"]
EVENT_FIELDS = ["eventid", "objectid", "clock", "value", "name", "severity", "acknowledged",
                "suppressed", "r_eventid", "opdata"]
MAX_LIMIT = 1000
# Acknowledge action bits (event.acknowledge `action`).
ACTIONS = ((1, "close"), (2, "acknowledge"), (4, "message"), (8, "change severity"),
           (16, "unacknowledge"), (32, "suppress"), (64, "unsuppress"), (128, "change to cause"),
           (256, "change to symptom"))
CURSOR_VERSION = 1
MAX_OPEN_IDS = 1000


def _int(value, default=0):
    found = number(value)
    return int(found) if isinstance(found, (int, float)) else default


# --- enrichment: hosts and host groups -------------------------------------------------------


def trigger_hosts(ctx, triggerids):
    """{triggerid: [{hostid, host, name}]} for the triggers (trigger.get selectHosts)."""
    triggerids = sorted({str(t) for t in triggerids if str(t) and str(t) != "0"}, key=int)
    if not triggerids:
        return {}
    rows = client.rows(
        ctx,
        "trigger.get",
        {"triggerids": triggerids, "output": ["triggerid"], "selectHosts": ["hostid", "host", "name"]},
    )
    return {str(r.get("triggerid")): _hosts(r.get("hosts")) for r in rows}


def _hosts(rows):
    return [
        {"hostid": str(h.get("hostid") or ""), "host": str(h.get("host") or ""), "name": str(h.get("name") or "")}
        for h in rows or []
        if isinstance(h, dict) and h.get("hostid")
    ]


def host_groups(ctx, hostids):
    """{hostid: [group names]} (host.get selectHostGroups)."""
    hostids = sorted({str(h) for h in hostids if str(h)}, key=int)
    if not hostids:
        return {}
    rows = client.rows(
        ctx, "host.get", {"hostids": hostids, "output": ["hostid"], "selectHostGroups": ["groupid", "name"]}
    )
    out = {}
    for row in rows:
        groups = row.get("hostgroups") if row.get("hostgroups") is not None else row.get("groups")
        out[str(row.get("hostid"))] = [str(g.get("name")) for g in groups or [] if isinstance(g, dict) and g.get("name")]
    return out


def compact(row, hosts, groups, now_s):
    """A problem (problem.get row, or event.get PROBLEM event) as tasks and events return it."""
    clock = _int(row.get("clock"))
    resolved = str(row.get("r_eventid") or "0") != "0"
    r_clock = _int(row.get("r_clock")) if resolved else 0
    end = r_clock if resolved and r_clock else now_s
    names = []
    for host in hosts:
        for group in groups.get(host["hostid"], []):
            if group not in names:
                names.append(group)
    return {
        "eventid": str(row.get("eventid") or ""),
        "name": str(row.get("name") or ""),
        "severity": _int(row.get("severity")),
        "severityName": severity_name(row.get("severity") or "0"),
        "status": "RESOLVED" if resolved else "PROBLEM",
        "acknowledged": flag(row.get("acknowledged")),
        "suppressed": flag(row.get("suppressed")),
        "clock": iso(clock),
        "resolvedAt": iso(r_clock) if resolved else None,
        "recoveryEventid": str(row.get("r_eventid")) if resolved else None,
        "durationSeconds": max(0, end - clock) if clock else 0,
        "triggerid": str(row.get("objectid") or ""),
        "hosts": hosts,
        "hostNames": [h["host"] for h in hosts],
        "hostGroups": names,
        "tags": tag_list(row.get("tags")),
        "tagStrings": tag_strings(row.get("tags")),
        "opdata": str(row.get("opdata") or ""),
    }


def enrich(ctx, rows, now_s, hosts_by_event=None):
    """compact() of every row, with hosts (from the rows' triggers, or `hosts_by_event`) and host
    groups, in two calls whatever the number of rows."""
    hosts_by_event = hosts_by_event or {}
    need = [r for r in rows if str(r.get("eventid")) not in hosts_by_event]
    by_trigger = trigger_hosts(ctx, [r.get("objectid") for r in need]) if need else {}
    per_row = []
    for row in rows:
        hosts = hosts_by_event.get(str(row.get("eventid")))
        if hosts is None:
            hosts = by_trigger.get(str(row.get("objectid")), [])
        per_row.append(hosts)
    groups = host_groups(ctx, [h["hostid"] for hosts in per_row for h in hosts])
    return [compact(row, hosts, groups, now_s) for row, hosts in zip(rows, per_row)]


# --- list-problems ---------------------------------------------------------------------------


def list_problems(ctx, severity, min_severity, host, host_group, tag, acknowledged, recent, since, limit):
    """Problems open now (and, with `recent`, those resolved within the OK display period),
    newest first, at most `limit`."""
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    now_s = int(ctx.now().timestamp())
    params = {
        "output": PROBLEM_FIELDS,
        "selectTags": ["tag", "value"],
        "sortfield": ["eventid"],
        "sortorder": "DESC",
        "limit": limit + 1,
    }
    wanted = severities(severity)
    floor = at_least(min_severity)
    if wanted and floor:
        wanted = [s for s in wanted if s in floor]
        if not wanted:
            raise RwError("invalid_input", "severity and minSeverity leave no severity to match")
    if wanted or floor:
        params["severities"] = wanted or floor
    params.update(resolve_filters(ctx, host, host_group))
    tags = tag_filters(tag)
    if tags:
        params.update({"tags": tags, "evaltype": 0})
    if acknowledged is not None:
        params["acknowledged"] = bool(acknowledged)
    if recent:
        params["recent"] = True
    start = when(since, "since", now_s)
    if start is not None:
        params["time_from"] = start
    rows = client.rows(ctx, "problem.get", params)
    items = enrich(ctx, rows[:limit], now_s)
    return {"count": len(items), "more": len(rows) > limit, "items": items}


# --- get-problem -----------------------------------------------------------------------------


def _actions(bits):
    value = _int(bits)
    return [name for bit, name in ACTIONS if value & bit]


def acknowledges(rows):
    out = []
    for ack in rows or []:
        if not isinstance(ack, dict):
            continue
        entry = {
            "clock": iso(ack.get("clock")),
            "userid": str(ack.get("userid") or ""),
            "username": str(ack.get("username") or ack.get("alias") or ""),
            "actions": _actions(ack.get("action")),
            "message": str(ack.get("message") or ""),
        }
        if "change severity" in entry["actions"]:
            entry["oldSeverity"] = severity_name(ack.get("old_severity") or "0")
            entry["newSeverity"] = severity_name(ack.get("new_severity") or "0")
        out.append(entry)
    out.sort(key=lambda a: a["clock"] or "")
    return out


def get_problem(ctx, eventid):
    """One problem by its eventid, resolved or not, with its trigger, the trigger's items, its
    acknowledgement history and its recovery time."""
    eventid = text(eventid, "eventid", limit=20)
    if not is_id(eventid):
        raise RwError("invalid_input", f"eventid must be a Zabbix event id (digits), got {eventid!r}")
    now_s = int(ctx.now().timestamp())
    found = client.rows(
        ctx,
        "event.get",
        {
            "eventids": [eventid],
            "output": EVENT_FIELDS,
            "selectHosts": ["hostid", "host", "name"],
            "selectTags": ["tag", "value"],
            "select_acknowledges": "extend",
        },
    )
    if not found:
        raise RwError("not_found", f"no event {eventid} (deleted, housekept, or on hosts this user cannot read)")
    event = found[0]
    if str(event.get("value")) == "0":
        raise RwError(
            "invalid_input",
            f"event {eventid} is a recovery (OK) event; pass the PROBLEM event's id (list-events shows both)",
        )
    if str(event.get("r_eventid") or "0") != "0":
        recovery = client.rows(ctx, "event.get", {"eventids": [str(event["r_eventid"])], "output": ["eventid", "clock", "userid"]})
        if recovery:
            event["r_clock"] = recovery[0].get("clock")
    hosts = _hosts(event.get("hosts"))
    problem = enrich(ctx, [event], now_s, {eventid: hosts})[0]
    triggers = client.rows(
        ctx,
        "trigger.get",
        {
            "triggerids": [problem["triggerid"]],
            "output": ["triggerid", "description", "expression", "recovery_expression", "priority", "value",
                       "lastchange", "comments", "url", "status"],
            "expandExpression": True,
            "selectItems": ["itemid", "hostid", "name", "key_", "value_type", "units", "lastclock", "lastvalue"],
        },
    ) if problem["triggerid"] else []
    trigger = triggers[0] if triggers else {}
    problem["trigger"] = (
        {
            "triggerid": str(trigger.get("triggerid") or ""),
            "description": str(trigger.get("description") or ""),
            "expression": str(trigger.get("expression") or ""),
            "recoveryExpression": str(trigger.get("recovery_expression") or ""),
            "priority": severity_name(trigger.get("priority") or "0"),
            "state": "PROBLEM" if str(trigger.get("value")) == "1" else "OK",
            "lastChange": iso(trigger.get("lastchange")),
            "enabled": str(trigger.get("status") or "0") == "0",
            "comments": str(trigger.get("comments") or ""),
            "url": str(trigger.get("url") or ""),
        }
        if trigger
        else None
    )
    problem["items"] = [
        {
            "itemid": str(i.get("itemid") or ""),
            "hostid": str(i.get("hostid") or ""),
            "name": str(i.get("name") or ""),
            "key": str(i.get("key_") or ""),
            "valueType": VALUE_TYPES.get(str(i.get("value_type")), str(i.get("value_type") or "")),
            "units": str(i.get("units") or ""),
            "lastValue": str(i.get("lastvalue") or ""),
            "lastClock": iso(i.get("lastclock")),
        }
        for i in trigger.get("items") or []
        if isinstance(i, dict)
    ]
    problem["acknowledges"] = acknowledges(event.get("acknowledges"))
    return problem


# --- list-events -----------------------------------------------------------------------------


def list_events(ctx, since, until, host, host_group, severity, value, limit):
    """Trigger events (problems raised and recoveries) in a timeframe, newest first."""
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    now_s = int(ctx.now().timestamp())
    start = when(since or "now-24h", "since", now_s)
    end = when(until, "until", now_s)
    value = text(value, "value", required=False, limit=20).lower()
    if value not in ("", "problem", "recovery"):
        raise RwError("invalid_input", f"value must be problem, recovery or empty; got {value!r}")
    params = {
        "source": 0,
        "object": 0,
        "output": EVENT_FIELDS,
        "selectHosts": ["hostid", "host", "name"],
        "selectTags": ["tag", "value"],
        "time_from": start,
        "sortfield": ["clock", "eventid"],
        "sortorder": "DESC",
        "limit": limit + 1,
    }
    if end is not None:
        params["time_till"] = end
    wanted = severities(severity)
    if wanted:
        params["severities"] = wanted
    if value:
        params["value"] = 1 if value == "problem" else 0
    params.update(resolve_filters(ctx, host, host_group))
    rows = client.rows(ctx, "event.get", params)
    items = []
    for row in rows[:limit]:
        hosts = _hosts(row.get("hosts"))
        problem_event = str(row.get("value")) == "1"
        items.append(
            {
                "eventid": str(row.get("eventid") or ""),
                "kind": "problem" if problem_event else "recovery",
                "name": str(row.get("name") or ""),
                "severityName": severity_name(row.get("severity") or "0") if problem_event else None,
                "clock": iso(row.get("clock")),
                "triggerid": str(row.get("objectid") or ""),
                "recoveryEventid": (str(row.get("r_eventid")) if str(row.get("r_eventid") or "0") != "0" else None)
                if problem_event
                else None,
                "acknowledged": flag(row.get("acknowledged")),
                "hostNames": [h["host"] for h in hosts],
                "tagStrings": tag_strings(row.get("tags")),
            }
        )
    return {"count": len(items), "more": len(rows) > limit, "items": items}


# --- the problem.changed event ---------------------------------------------------------------


def fingerprint(row):
    """What an `updated` event reports a change of: severity, acknowledged, suppressed and the
    number of acknowledge actions (messages, severity changes, ...)."""
    acks = row.get("acknowledges")
    count = len(acks) if isinstance(acks, list) else _int(acks)
    return f"{_int(row.get('severity'))}|{_int(row.get('acknowledged'))}|{_int(row.get('suppressed'))}|{count}"


def envelope(payload, kind, version):
    """An rw.events.v1 envelope. `self` is false: this plugin never writes to Zabbix."""
    subject = {
        "type": "problem",
        "key": payload["eventid"],
        "external_id": payload["eventid"],
        "title": (payload["name"] or f"event {payload['eventid']}")[:512],
        "state": payload["status"],
    }
    match = {"host": payload["hostNames"], "hostGroup": payload["hostGroups"], "tag": payload["tagStrings"]}
    if payload.get("severityName"):
        match["severity"] = payload["severityName"]
    return {"subject": subject, "kind": kind, "self": False, "version": version, "match": match, "payload": payload}


def parse_cursor(cursor):
    """(at, highest eventid seen, {open eventid: fingerprint})."""
    try:
        state = json.loads(cursor)
        at = int(state["at"])
        highest = int(state["max"])
        known = {str(k): str(v) for k, v in (state.get("open") or {}).items()}
        if state.get("v") != CURSOR_VERSION or at <= 0 or highest < 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RwError("invalid_input", "cursor is not a problem.changed cursor") from None
    return at, highest, known


def make_cursor(at, highest, known):
    """The next cursor; the newest MAX_OPEN_IDS open problems are remembered. A dropped one that is
    still open is reported again as `created` with the same version, which the platform drops as a
    repeat."""
    newest = sorted(known.items(), key=lambda kv: int(kv[0]), reverse=True)[:MAX_OPEN_IDS]
    return json.dumps({"v": CURSOR_VERSION, "at": at, "max": highest, "open": dict(newest)}, separators=(",", ":"))


def pushdown(filter_):
    """problem.get `severities` from the subscriptions' filter hint (severity names); unknown values
    are ignored, the platform matches every event anyway."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    out = []
    for value in filter_.get("severity") or []:
        try:
            out.extend(s for s in severities(value) if s not in out)
        except RwError:
            continue
    return sorted(out)


def poll(ctx, cursor, filter_, max_problems):
    """(events oldest first, next cursor).

    State diff over problem.get (open plus recently resolved), keyed by eventid:
    - no cursor: remember the problems open now and the highest eventid, emit nothing;
    - created: an eventid above the cursor's highest (a problem raised since the last poll; one
      that also resolved since then gets `closed` right after);
    - updated: a known open problem whose severity, acknowledged or suppressed flag, or number of
      acknowledge actions changed (version: the poll time);
    - closed: a known open problem now resolved (version: its recovery time);
    - a known open problem problem.get no longer returns (resolved longer ago than the OK display
      period, cut by maxProblems, or filtered out) is read with event.get: `closed` when resolved,
      `deleted` when gone, kept otherwise."""
    now_s = int(ctx.now().timestamp())
    state = parse_cursor(cursor) if cursor else None
    severities_wanted = pushdown(filter_)
    params = {
        "output": PROBLEM_FIELDS,
        "recent": True,
        "selectTags": ["tag", "value"],
        "selectAcknowledges": "count",
        "sortfield": ["eventid"],
        "sortorder": "DESC",
        "limit": max_problems + 1,
    }
    if severities_wanted:
        params["severities"] = severities_wanted
    rows = client.rows(ctx, "problem.get", params)[:max_problems]
    rows.sort(key=lambda r: _int(r.get("eventid")))
    open_rows = {str(r["eventid"]): r for r in rows if r.get("eventid") and str(r.get("r_eventid") or "0") == "0"}
    highest_now = max([_int(r.get("eventid")) for r in rows] or [0])

    if not cursor:
        return [], make_cursor(now_s, highest_now, {eid: fingerprint(r) for eid, r in open_rows.items()})

    _, highest, known = state
    seen = {str(r.get("eventid")) for r in rows}
    emit = []  # (row, kind, version) oldest first
    for row in rows:
        eid = str(row.get("eventid"))
        resolved = str(row.get("r_eventid") or "0") != "0"
        if eid in known:
            if resolved:
                emit.append((row, "closed", iso(row.get("r_clock")) or iso(now_s)))
            elif fingerprint(row) != known[eid]:
                emit.append((row, "updated", iso(now_s)))
        elif _int(eid) > highest:
            emit.append((row, "created", iso(row.get("clock")) or iso(now_s)))
            if resolved:
                emit.append((row, "closed", iso(row.get("r_clock")) or iso(now_s)))

    still_open = {eid: fingerprint(r) for eid, r in open_rows.items()}
    missing = sorted((eid for eid in known if eid not in seen), key=int)
    gone_hosts = {}
    if missing:
        events = client.rows(
            ctx,
            "event.get",
            {"eventids": missing, "output": EVENT_FIELDS, "selectHosts": ["hostid", "host", "name"],
             "selectTags": ["tag", "value"]},
        )
        by_id = {str(e.get("eventid")): e for e in events}
        for eid in missing:
            event = by_id.get(eid)
            if event is None:
                gone = {"eventid": eid, "objectid": "0", "clock": "0", "r_eventid": "0", "name": "", "severity": "0"}
                gone_hosts[eid] = []
                emit.append((gone, "deleted", iso(now_s)))
            elif str(event.get("r_eventid") or "0") != "0":
                gone_hosts[eid] = _hosts(event.get("hosts"))
                emit.append((event, "closed", iso(now_s)))
            else:
                still_open[eid] = known[eid]   # still open, not returned this time: keep what we knew

    events_out = []
    if emit:
        unique = []
        for row, _, _ in emit:
            if all(row is not other for other in unique):
                unique.append(row)
        hosts_by_event = {eid: hosts for eid, hosts in gone_hosts.items()}
        payloads = {str(r.get("eventid")): p for r, p in zip(unique, enrich(ctx, unique, now_s, hosts_by_event))}
        for row, kind, version in emit:
            payload = dict(payloads[str(row.get("eventid"))])
            if kind == "deleted":
                payload.update({"status": "DELETED", "severity": None, "severityName": None})
            events_out.append(envelope(payload, kind, version))
    order = {"created": 0, "updated": 1, "closed": 2, "deleted": 2}
    events_out.sort(key=lambda e: (e["version"] or "", order[e["kind"]], int(e["subject"]["key"])))
    return events_out[:500], make_cursor(now_s, max(highest, highest_now), still_open)
