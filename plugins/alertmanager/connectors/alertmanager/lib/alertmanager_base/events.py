"""The alert.firing event: an alert started firing (created) or resolved (closed).

The subject is the alert, keyed by its fingerprint (a hash of its label set: the same alert firing
again later has the same key, and a later `created` version). Two sources build the same envelope:

- poll (GET /api/v2/alerts, every minute): Alertmanager has no "changed since" query and drops an
  alert from the API once it resolves, so this is a state-diff poll. The cursor holds the
  fingerprints seen firing (with alert name and start). `created` when an alert is first seen
  active (version: its startsAt), `closed` when a known one is no longer listed (version: the poll's
  time). An alert silenced or inhibited after it fired stays open quietly; one that was suppressed
  from the start is `created` when it becomes active, unless `includeSuppressed` is set. The first
  run reads the firing alerts, remembers them and emits nothing, so a subscription starts from the
  present. No filter pushdown: a narrowed query would make every alert outside it look resolved.
- webhook (Alertmanager's webhook_config, no ref): the notification carries the alerts in full.
  `created` for each firing alert (version: startsAt; Alertmanager re-sends firing alerts every
  repeat_interval, which repeat the version), `closed` for each resolved one (version: endsAt).

`self` is always false: this plugin never writes to Alertmanager (no silences, no alerts).
"""

import json

from . import alerts as alerts_
from . import client
from .errors import RwError
from .util import epoch, iso

CURSOR_VERSION = 1
MAX_OPEN = 400
MAX_EVENTS = 500
WEBHOOK_VERSION = "4"


def payload(alert):
    """The event payload from a compact alert (alerts.compact): match fields at the top level."""
    labels = alert.get("labels") or {}
    out = {
        "fingerprint": alert.get("fingerprint") or "",
        "alertname": alert.get("alertname") or labels.get("alertname", ""),
        "status": alert.get("status") or "firing",
        "state": alert.get("state") or "",
        "severity": labels.get("severity", ""),
        "startsAt": alert.get("startsAt"),
        "endsAt": alert.get("endsAt"),
        "summary": alert.get("summary") or "",
        "description": alert.get("description") or "",
        "runbookUrl": alert.get("runbookUrl") or "",
        "generatorURL": alert.get("generatorURL") or "",
        "labels": dict(labels),
        "annotations": dict(alert.get("annotations") or {}),
        "labelPairs": sorted(f"{k}={v}" for k, v in labels.items()),
        "receivers": list(alert.get("receivers") or []),
        "silencedBy": list(alert.get("silencedBy") or []),
        "inhibitedBy": list(alert.get("inhibitedBy") or []),
    }
    for name in ("namespace", "service", "team"):
        if labels.get(name):
            out[name] = labels[name]
    return out


MATCH_FIELDS = ("alertname", "severity", "namespace", "service", "team")


def envelope(body, kind, version):
    title = body["alertname"] + (f": {body['summary']}" if body.get("summary") else "")
    match = {name: body[name] for name in MATCH_FIELDS if body.get(name)}
    match["receiver"] = body.get("receivers") or []
    match["label"] = body.get("labelPairs") or []
    return {
        "subject": {"type": "alert", "key": body["fingerprint"], "external_id": body["fingerprint"],
                    "title": title[:512], "state": body["status"]},
        "kind": kind,
        "self": False,
        "version": version,
        "match": match,
        "payload": body,
    }


# --- poll -----------------------------------------------------------------------------------


def parse_cursor(cursor):
    """(first poll's time, {fingerprint: [alertname, startsAt]}) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        first = float(state["first"])
        opened = state.get("open") or {}
        if state.get("v") != CURSOR_VERSION or first <= 0 or not isinstance(opened, dict):
            raise ValueError
        opened = {str(k): [str(v[0]), v[1]] for k, v in opened.items()}
    except (ValueError, TypeError, KeyError, IndexError):
        raise RwError("invalid_input", "cursor is not an alert.firing cursor") from None
    return first, opened


def make_cursor(first, now, opened):
    """The next cursor: the first poll's time (the subscription's floor), this poll's time and the open
    alerts, newest first, capped at MAX_OPEN. A dropped alert that is still firing is re-emitted as
    `created` with the same version, which the platform drops as a repeat."""
    ordered = sorted(opened.items(), key=lambda kv: (kv[1][1] or "", kv[0]), reverse=True)[:MAX_OPEN]
    return json.dumps({"v": CURSOR_VERSION, "first": round(first, 3), "at": round(now, 3),
                       "open": dict(ordered)}, separators=(",", ":"))


def _resolved_body(fingerprint, alertname, starts_at, now_iso):
    return {
        "fingerprint": fingerprint, "alertname": alertname, "status": "resolved", "state": "", "severity": "",
        "startsAt": starts_at, "endsAt": now_iso, "summary": "", "description": "", "runbookUrl": "",
        "generatorURL": "", "labels": {"alertname": alertname} if alertname else {}, "annotations": {},
        "labelPairs": [f"alertname={alertname}"] if alertname else [], "receivers": [], "silencedBy": [],
        "inhibitedBy": [],
    }


def poll(ctx, cursor, include_suppressed):
    """(events oldest first, next cursor). See the module docstring."""
    now = epoch(ctx.now())
    now_iso = iso(now)
    known = parse_cursor(cursor) if cursor else None
    doc = client.get(ctx, "alerts")
    if not isinstance(doc, list):
        raise RwError("internal", "Alertmanager's alerts answer is not a list")
    firing = {}
    for raw in doc:
        if not isinstance(raw, dict) or not raw.get("fingerprint"):
            continue
        body = payload(alerts_.compact(raw))
        firing[body["fingerprint"]] = body

    def eligible(body):
        return body["state"] == "active" or (include_suppressed and body["state"] == "suppressed")

    if not cursor:
        opened = {fp: [b["alertname"], b["startsAt"]] for fp, b in firing.items() if eligible(b)}
        return [], make_cursor(now, now, opened)

    first, opened = known
    events = []
    for fp, (name, starts_at) in opened.items():
        if fp not in firing:
            events.append(envelope(_resolved_body(fp, name, starts_at, now_iso), "closed", now_iso))
    fresh = sorted((b for fp, b in firing.items() if fp not in opened and eligible(b)),
                   key=lambda b: (b["startsAt"] or "", b["fingerprint"]))
    room = MAX_EVENTS - len(events)
    for body in fresh[: max(room, 0)]:
        events.append(envelope(body, "created", body["startsAt"] or now_iso))
    events.sort(key=lambda e: (e["version"] or "", e["subject"]["key"]))

    still = {fp: v for fp, v in opened.items() if fp in firing}
    still.update({b["fingerprint"]: [b["alertname"], b["startsAt"]] for b in fresh[: max(room, 0)]})
    return events, make_cursor(first, now, still)


# --- webhook --------------------------------------------------------------------------------


def from_webhook(body):
    """Envelopes for the alerts in one Alertmanager webhook notification (payload version 4)."""
    if not isinstance(body, dict) or not isinstance(body.get("alerts"), list):
        raise RwError("invalid_input", "the body is not an Alertmanager webhook notification (no alerts list)")
    if str(body.get("version", WEBHOOK_VERSION)) != WEBHOOK_VERSION:
        raise RwError("invalid_input", f"unsupported webhook payload version {body.get('version')!r} (expected 4)")
    receiver = body.get("receiver") or ""
    events = []
    for raw in body["alerts"]:
        if not isinstance(raw, dict) or not raw.get("fingerprint"):
            continue
        status = raw.get("status") or "firing"
        compact = alerts_.compact({**raw, "status": {"state": "active" if status == "firing" else ""},
                                   "receivers": [{"name": receiver}] if receiver else []})
        compact["status"] = status
        data = payload(compact)
        if status == "resolved":
            events.append(envelope(data, "closed", data["endsAt"] or data["startsAt"]))
        else:
            data["endsAt"] = None
            events.append(envelope(data, "created", data["startsAt"]))
    events.sort(key=lambda e: (e["version"] or "", e["subject"]["key"]))
    return events[:MAX_EVENTS]
