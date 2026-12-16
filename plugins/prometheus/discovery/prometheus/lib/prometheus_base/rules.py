"""Alerts and rules: what is firing or pending, and each rule group's health and last evaluation.

https://prometheus.io/docs/prometheus/latest/querying/api/#alerts
https://prometheus.io/docs/prometheus/latest/querying/api/#rules
"""

from . import client
from .errors import RwError
from .util import clamp, iso_text, number, text

STATES = ("firing", "pending")
RULE_TYPES = ("alert", "record")
_STATE_ORDER = {"firing": 0, "pending": 1, "inactive": 2}


def _names(value):
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def compact_alert(alert):
    labels = dict(alert.get("labels") or {})
    annotations = dict(alert.get("annotations") or {})
    out = {
        "alertname": labels.pop("alertname", ""),
        "state": alert.get("state") or "",
        "severity": labels.get("severity", ""),
        "activeAt": iso_text(alert.get("activeAt")),
        "value": number(alert.get("value")),
        "labels": labels,
        "summary": annotations.pop("summary", ""),
        "description": annotations.pop("description", ""),
        "runbookUrl": annotations.pop("runbook_url", ""),
        "annotations": annotations,
    }
    if alert.get("keepFiringSince"):
        out["keepFiringSince"] = iso_text(alert.get("keepFiringSince"))
    return out


def list_alerts(ctx, state, alertname, max_items):
    """The alerts Prometheus's rules hold now (firing or pending), newest first, filtered by state
    and alert name, at most `max_items`; counts by state and by alert name over all of them."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    state = text(state, "state", required=False).lower()
    if state and state not in STATES:
        raise RwError("invalid_input", f"state must be firing, pending or empty, got {state!r}")
    names = set(_names(alertname))
    data, warnings = client.get(ctx, "alerts")
    alerts = [compact_alert(a) for a in (data or {}).get("alerts") or [] if isinstance(a, dict)]
    by_state, by_name = {}, {}
    for a in alerts:
        by_state[a["state"]] = by_state.get(a["state"], 0) + 1
        by_name[a["alertname"]] = by_name.get(a["alertname"], 0) + 1
    rows = [a for a in alerts if (not state or a["state"] == state) and (not names or a["alertname"] in names)]
    rows.sort(key=lambda a: (a["activeAt"] or "", a["alertname"]), reverse=True)
    rows.sort(key=lambda a: _STATE_ORDER.get(a["state"], 3))
    return {
        "total": len(rows),
        "omitted": max(len(rows) - max_items, 0),
        "byState": by_state,
        "byAlertname": dict(sorted(by_name.items())),
        "items": rows[:max_items],
        "warnings": warnings,
    }


def _rule_row(group, rule):
    alerts = [a for a in rule.get("alerts") or [] if isinstance(a, dict)]
    row = {
        "group": group.get("name") or "",
        "name": rule.get("name") or "",
        "type": "alert" if rule.get("type") == "alerting" else "record",
        "health": rule.get("health") or "",
        "lastError": rule.get("lastError") or "",
        "lastEvaluation": iso_text(rule.get("lastEvaluation")),
        "evaluationSeconds": number(rule.get("evaluationTime")),
        "query": rule.get("query") or "",
        "labels": dict(rule.get("labels") or {}),
    }
    if row["type"] == "alert":
        row["state"] = rule.get("state") or "inactive"
        row["forSeconds"] = number(rule.get("duration")) or 0
        row["firing"] = sum(1 for a in alerts if a.get("state") == "firing")
        row["pending"] = sum(1 for a in alerts if a.get("state") == "pending")
        row["summary"] = (rule.get("annotations") or {}).get("summary", "")
    return row


def list_rules(ctx, rule_type, group, only_problems, max_items):
    """Rule groups (file, interval, last evaluation, counts) and their rules (state, health,
    lastError, last evaluation), problems first, at most `max_items` rules."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    rule_type = text(rule_type, "type", required=False).lower()
    if rule_type and rule_type not in RULE_TYPES:
        raise RwError("invalid_input", f"type must be alert, record or empty, got {rule_type!r}")
    groups_wanted = _names(group)
    params = [("type", rule_type)] + [("rule_group[]", g) for g in groups_wanted]
    data, warnings = client.get(ctx, "rules", params)
    groups, rows = [], []
    for g in (data or {}).get("groups") or []:
        if not isinstance(g, dict) or (groups_wanted and g.get("name") not in groups_wanted):
            continue
        these = [_rule_row(g, r) for r in g.get("rules") or [] if isinstance(r, dict)]
        if rule_type:
            these = [r for r in these if r["type"] == rule_type]
        groups.append({
            "name": g.get("name") or "",
            "file": g.get("file") or "",
            "intervalSeconds": number(g.get("interval")),
            "lastEvaluation": iso_text(g.get("lastEvaluation")),
            "evaluationSeconds": number(g.get("evaluationTime")),
            "rules": len(these),
            "unhealthy": sum(1 for r in these if r["health"] not in ("ok", "unknown", "")),
            "firing": sum(1 for r in these if r.get("state") == "firing"),
            "pending": sum(1 for r in these if r.get("state") == "pending"),
        })
        rows += these

    def problem(r):
        return r["health"] not in ("ok", "unknown", "") or r.get("state") in STATES

    if only_problems:
        rows = [r for r in rows if problem(r)]
    rows.sort(key=lambda r: (0 if r["health"] not in ("ok", "unknown", "") else 1,
                             _STATE_ORDER.get(r.get("state", "inactive"), 3), r["group"], r["name"]))
    return {
        "groups": groups,
        "total": len(rows),
        "omitted": max(len(rows) - max_items, 0),
        "rules": rows[:max_items],
        "warnings": warnings,
    }
