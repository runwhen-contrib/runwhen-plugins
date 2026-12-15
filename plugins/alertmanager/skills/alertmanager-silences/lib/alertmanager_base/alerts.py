"""Alerts and alert groups (API v2), compact, filtered by matchers, state and receiver.

https://github.com/prometheus/alertmanager/blob/main/api/v2/openapi.yaml (getAlerts, getAlertGroups)
"""

import re

from . import client
from .errors import RwError
from .util import clamp, iso_text, matchers, text

STATES = ("active", "suppressed", "unprocessed")
_STATE_ORDER = {"active": 0, "unprocessed": 1, "suppressed": 2}
_SEVERITY_ORDER = {"critical": 0, "error": 1, "warning": 2, "info": 3}


def compact(alert):
    """One alert as the tasks and the event return it: flat where possible."""
    labels = dict(alert.get("labels") or {})
    annotations = dict(alert.get("annotations") or {})
    status = alert.get("status") if isinstance(alert.get("status"), dict) else {}
    receivers = [r.get("name") for r in alert.get("receivers") or [] if isinstance(r, dict) and r.get("name")]
    out = {
        "fingerprint": alert.get("fingerprint") or "",
        "alertname": labels.get("alertname", ""),
        "state": status.get("state") or "",
        "severity": labels.get("severity", ""),
        "startsAt": iso_text(alert.get("startsAt")),
        "endsAt": iso_text(alert.get("endsAt")),
        "updatedAt": iso_text(alert.get("updatedAt")),
        "summary": annotations.get("summary", ""),
        "description": annotations.get("description", ""),
        "runbookUrl": annotations.get("runbook_url", ""),
        "labels": labels,
        "annotations": annotations,
        "receivers": receivers,
        "silencedBy": [s for s in status.get("silencedBy") or [] if isinstance(s, str)],
        "inhibitedBy": [s for s in status.get("inhibitedBy") or [] if isinstance(s, str)],
        "generatorURL": alert.get("generatorURL") or "",
    }
    muted = [s for s in status.get("mutedBy") or [] if isinstance(s, str)]
    if muted:
        out["mutedBy"] = muted
    return out


def _params(filter_, receiver, active, silenced, inhibited, unprocessed):
    params = [("filter", m) for m in matchers(filter_)]
    receiver = text(receiver, "receiver", required=False, limit=500)
    if receiver:
        try:
            re.compile(receiver)
        except re.error:
            raise RwError("invalid_input", f"receiver must be a regular expression, got {receiver!r}") from None
        params.append(("receiver", receiver))
    flags = {"active": active, "silenced": silenced, "inhibited": inhibited}
    if unprocessed is not None:
        flags["unprocessed"] = unprocessed
    for name, value in flags.items():
        if value is not None and value is not True:
            params.append((name, "false"))
    return params


def _sort_key(a):
    return (_STATE_ORDER.get(a["state"], 3), _SEVERITY_ORDER.get(a["severity"], 4))


def list_alerts(ctx, filter_, receiver, active, silenced, inhibited, unprocessed, max_items):
    """Alerts Alertmanager holds (not resolved), active first, then by severity and newest first, at most
    `max_items`; counts by state, severity and alert name over every alert that matched."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    doc = client.get(ctx, "alerts", _params(filter_, receiver, active, silenced, inhibited, unprocessed))
    if not isinstance(doc, list):
        raise RwError("internal", "Alertmanager's alerts answer is not a list")
    rows = [compact(a) for a in doc if isinstance(a, dict)]
    counts = {"byState": {}, "bySeverity": {}, "byAlertname": {}}
    for a in rows:
        for key, value in (("byState", a["state"]), ("bySeverity", a["severity"] or "none"),
                           ("byAlertname", a["alertname"])):
            counts[key][value] = counts[key].get(value, 0) + 1
    rows.sort(key=lambda a: (a["startsAt"] or "", a["fingerprint"]), reverse=True)
    rows.sort(key=_sort_key)
    return {
        "total": len(rows),
        "omitted": max(len(rows) - max_items, 0),
        **{k: dict(sorted(v.items())) for k, v in counts.items()},
        "items": rows[:max_items],
    }


def list_groups(ctx, filter_, receiver, active, silenced, inhibited, max_items, max_per_group):
    """Alert groups as Alertmanager's routing tree groups them (group labels, receiver), each with its
    alert count by state and its alerts (at most `max_per_group`), groups with active alerts first."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    max_per_group = clamp(max_per_group, 0, 1000, "maxPerGroup")
    doc = client.get(ctx, "alerts/groups", _params(filter_, receiver, active, silenced, inhibited, None))
    if not isinstance(doc, list):
        raise RwError("internal", "Alertmanager's alert groups answer is not a list")
    groups = []
    for g in doc:
        if not isinstance(g, dict):
            continue
        alerts = [compact(a) for a in g.get("alerts") or [] if isinstance(a, dict)]
        alerts.sort(key=_sort_key)
        by_state = {}
        for a in alerts:
            by_state[a["state"]] = by_state.get(a["state"], 0) + 1
        receiver_ = g.get("receiver") if isinstance(g.get("receiver"), dict) else {}
        groups.append({
            "labels": dict(g.get("labels") or {}),
            "receiver": receiver_.get("name") or "",
            "alerts": len(alerts),
            "byState": by_state,
            "alertnames": sorted({a["alertname"] for a in alerts}),
            "items": alerts[:max_per_group],
        })
    groups.sort(key=lambda g: (0 if g["byState"].get("active") else 1, -g["alerts"],
                               sorted(g["labels"].items()), g["receiver"]))
    return {"total": len(groups), "omitted": max(len(groups) - max_items, 0), "groups": groups[:max_items]}
