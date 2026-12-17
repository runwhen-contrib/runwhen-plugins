"""Triggered (fired) alerts: Splunk's unexpired triggered-alert instances (alerts/fired_alerts), the results of the
search job that triggered one, and the alert.fired poll that diffs the open set.

`servicesNS/-/-/alerts/fired_alerts/-` lists every instance across saved searches; `.../fired_alerts/<name>` one saved
search's. An instance lasts until its alert.expires (24h by default), then Splunk drops it.
"""

import json

from . import client
from .errors import RwError
from .util import as_bool, as_int, bound_rows, clamp, epoch, epoch_from, iso_from_epoch, severity_label, split_list, splunk_time, text, trim_fields

PATH = "servicesNS/-/-/alerts/fired_alerts"
MAX_INSTANCES = 5000


def instance(name, content, acl):
    trigger = as_int(content.get("trigger_time"))
    return {
        "savedSearch": str(content.get("savedsearch_name") or ""),
        "app": str(acl.get("app") or ""),
        "owner": str(acl.get("owner") or ""),
        "sid": str(content.get("sid") or name),
        "severity": as_int(content.get("severity")),
        "severityLabel": severity_label(content.get("severity")),
        "triggerTime": iso_from_epoch(trigger),
        "triggerEpoch": trigger,
        "expires": str(content.get("expiration_time_rendered") or ""),
        "alertType": str(content.get("alert_type") or ""),
        "actions": split_list(content.get("actions")),
        "digestMode": as_bool(content.get("digest_mode")),
        "triggeredAlerts": as_int(content.get("triggered_alerts")),
        "resultCount": as_int(content.get("result_count")),
    }


def read_instances(ctx, saved_search, max_items):
    """(instances newest first, complete): complete is false when Splunk has more than max_items."""
    path = f"{PATH}/{client.segment(saved_search) if saved_search else '-'}"
    doc = client.rest_get(ctx, path, {"count": max_items})
    found = [instance(n, c, a) for n, c, a in client.entries(doc)]
    found = [i for i in found if i["savedSearch"]]
    found.sort(key=lambda i: (-(i["triggerEpoch"] or 0), i["savedSearch"], i["sid"]))
    return found, client.total_of(doc, len(found)) <= len(found)


def _public(item):
    return {k: v for k, v in item.items() if k != "triggerEpoch"}


def list_fired_alerts(ctx, saved_search, min_severity, since, limit):
    saved_search = text(saved_search, "savedSearch", required=False, limit=1024)
    min_severity = clamp(min_severity or 1, 1, 6, "minSeverity")
    limit = clamp(limit, 1, 1000, "limit")
    floor = None
    since_text = text(since, "since", required=False)
    if since_text:
        relative = splunk_time(since_text, "since", "-24h")
        floor = _since_epoch(relative, epoch(ctx.now()))
    try:
        found, complete = read_instances(ctx, saved_search, MAX_INSTANCES)
    except RwError as exc:
        if exc.code == "not_found" and saved_search:
            found, complete = [], True
        else:
            raise
    items = [
        i for i in found
        if (i["severity"] or 0) >= min_severity and (floor is None or (i["triggerEpoch"] or 0) >= floor)
    ]
    by_search = {}
    for item in items:
        entry = by_search.setdefault(
            item["savedSearch"],
            {"savedSearch": item["savedSearch"], "app": item["app"], "count": 0, "latest": item["triggerTime"],
             "severity": item["severity"], "severityLabel": item["severityLabel"]},
        )
        entry["count"] += 1
    summary = sorted(by_search.values(), key=lambda s: (s["latest"] or ""), reverse=True)
    return {
        "total": len(items),
        "omitted": max(len(items) - limit, 0),
        "complete": complete,
        "bySavedSearch": summary,
        "items": [_public(i) for i in items[:limit]],
    }


_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def _since_epoch(value, now):
    """Epoch seconds for a `since` filter: epoch as is, `-<n><s|m|h|d|w>` from now; snaps (@d) are ignored."""
    try:
        return float(value)
    except ValueError:
        pass
    text_value = value.split("@", 1)[0]
    if text_value.startswith("-") and len(text_value) > 2 and text_value[-1] in _UNITS and text_value[1:-1].isdigit():
        return now - int(text_value[1:-1]) * _UNITS[text_value[-1]]
    if text_value in ("", "now", "0"):
        return None if text_value != "now" else now
    raise RwError("invalid_input", f"since must be -<n>m|h|d|w or epoch seconds for fired alerts; got {value!r}")


def get_alert_results(ctx, sid, max_results, max_bytes, timeout):
    sid = text(sid, "sid", limit=512)
    limit = clamp(max_results, 1, 10000, "maxResults")
    try:
        answer = client.job_results(ctx, sid, limit + 1, max_time=timeout)
    except RwError as exc:
        if exc.code == "not_found":
            raise RwError(
                "not_found",
                f"Splunk has no search job {sid!r}: its artifact expired or was reaped. Re-run the saved search's "
                "SPL over the window before the trigger time with splunk-search/search instead",
            ) from None
        raise
    fields, rows = trim_fields(answer["fields"], answer["results"])
    more = len(rows) > limit
    rows, omitted = bound_rows(rows[:limit], max_bytes)
    return {
        "sid": sid,
        "fields": fields,
        "results": rows,
        "count": len(rows),
        "truncated": more or omitted > 0,
        "omitted": omitted,
        "messages": answer["messages"],
    }


# ------------------------------------------------------------------ alert.fired poll

def _payload(name, group, latest):
    return {
        "savedSearch": name,
        "app": latest["app"],
        "owner": latest["owner"],
        "severity": latest["severity"],
        "severityLabel": latest["severityLabel"],
        "alertType": latest["alertType"],
        "actions": latest["actions"],
        "open": len(group),
        "latest": {
            "sid": latest["sid"],
            "triggerTime": latest["triggerTime"],
            "expires": latest["expires"],
            "resultCount": latest["resultCount"],
        },
    }


def _envelope(name, kind, version, payload):
    match = {"savedSearch": name}
    for key in ("app", "owner"):
        if payload.get(key):
            match[key] = payload[key]
    if payload.get("severityLabel"):
        match["severity"] = payload["severityLabel"]
    return {
        "subject": {"type": "alert", "key": name, "title": name, "state": "TRIGGERED" if kind != "closed" else "EXPIRED"},
        "kind": kind,
        "self": False,
        "version": version,
        "match": match,
        "payload": payload,
    }


def parse_cursor(cursor):
    cursor = (cursor or "").strip()
    if not cursor:
        return None
    try:
        state = json.loads(cursor)
    except ValueError:
        raise RwError("invalid_input", "cursor is not one this task wrote (not JSON)") from None
    if not isinstance(state, dict) or state.get("v") != 1 or not isinstance(state.get("open"), dict):
        raise RwError("invalid_input", "cursor is not one this task wrote (expected {v: 1, at, open})")
    known = {}
    for name, value in state["open"].items():
        if not isinstance(value, list) or not value or not isinstance(value[0], (int, float)):
            raise RwError("invalid_input", "cursor is not one this task wrote (open: {name: [trigger, app, owner, severity]})")
        known[str(name)] = (list(value) + ["", "", None])[:4]
    state["open"] = known
    return state


def poll(ctx, cursor, max_instances):
    """(events, nextCursor). The open set is every saved search with an unexpired triggered instance; the cursor
    remembers each one's latest trigger time (and its app, owner and severity, for the closed event). created: a
    saved search that had none open now has one. updated: an open one triggered again. closed: every instance of an
    open one expired. No cursor: read the open set, emit nothing, so a new subscription starts from the present. A
    cut-short read (more than maxInstances) closes nothing."""
    state = parse_cursor(cursor)
    now = epoch(ctx.now())
    found, complete = read_instances(ctx, "", clamp(max_instances, 1, MAX_INSTANCES, "maxInstances"))
    groups = {}
    for item in found:
        groups.setdefault(item["savedSearch"], []).append(item)
    latest = {name: group[0] for name, group in groups.items()}   # found is newest first
    open_now = {
        name: [int(item["triggerEpoch"] or 0), item["app"], item["owner"], item["severity"]]
        for name, item in latest.items()
    }
    events = []
    if state is not None:
        known = state["open"]
        floor = int(state.get("at") or 0) - 3600
        for name, (trigger, *_rest) in open_now.items():
            if name not in known:
                if trigger >= floor:
                    events.append(_envelope(name, "created", iso_from_epoch(trigger), _payload(name, groups[name], latest[name])))
            elif trigger > known[name][0]:
                events.append(_envelope(name, "updated", iso_from_epoch(trigger), _payload(name, groups[name], latest[name])))
        for name, (trigger, app, owner, severity) in known.items():
            if name in open_now:
                continue
            if not complete:
                open_now[name] = [trigger, app, owner, severity]   # not read this time: keep it open rather than guess
                continue
            payload = {
                "savedSearch": name,
                "app": app or "",
                "owner": owner or "",
                "severity": severity,
                "severityLabel": severity_label(severity),
                "open": 0,
                "latest": {"triggerTime": iso_from_epoch(trigger)},
            }
            events.append(_envelope(name, "closed", iso_from_epoch(now), payload))
    events.sort(key=lambda e: (epoch_from(e["version"]) or 0, e["subject"]["key"]))
    next_cursor = json.dumps({"v": 1, "at": int(now), "open": dict(sorted(open_now.items()))}, separators=(",", ":"))
    return events[:500], next_cursor
