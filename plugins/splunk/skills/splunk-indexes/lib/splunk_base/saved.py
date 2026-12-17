"""Saved searches and alerts as Splunk defines them (saved/searches), and how the scheduler ran them
(scheduler.log in _internal)."""

import fnmatch

from . import client, spl
from .errors import RwError
from .util import as_bool, as_int, clamp, epoch_from, iso_from_epoch, severity_label, spl_string, splunk_time, split_list, text

LIST_PATH = "servicesNS/-/-/saved/searches"
MAX_ITEMS = 5000


def is_alert(content):
    """Splunk shows a scheduled search as an alert when it has a trigger condition, an action, or is tracked."""
    if not as_bool(content.get("is_scheduled")):
        return False
    alert_type = str(content.get("alert_type") or "").strip().lower()
    return (alert_type not in ("", "always")) or bool(split_list(content.get("actions"))) or as_bool(content.get("alert.track"))


def compact(name, content, acl, known_indexes=None):
    query = str(content.get("search") or "")
    alert = None
    if is_alert(content):
        alert = {
            "type": str(content.get("alert_type") or ""),
            "comparator": str(content.get("alert_comparator") or ""),
            "threshold": str(content.get("alert_threshold") or ""),
            "condition": str(content.get("alert_condition") or ""),
            "severity": as_int(content.get("alert.severity")),
            "severityLabel": severity_label(content.get("alert.severity")),
            "actions": split_list(content.get("actions")),
            "digestMode": as_bool(content.get("alert.digest_mode", True)),
            "suppress": as_bool(content.get("alert.suppress")),
            "suppressPeriod": str(content.get("alert.suppress.period") or ""),
            "expires": str(content.get("alert.expires") or ""),
        }
    return {
        "name": name,
        "app": str(acl.get("app") or ""),
        "owner": str(acl.get("owner") or ""),
        "sharing": str(acl.get("sharing") or ""),
        "description": str(content.get("description") or ""),
        "search": query,
        "earliest": str(content.get("dispatch.earliest_time") or ""),
        "latest": str(content.get("dispatch.latest_time") or ""),
        "scheduled": as_bool(content.get("is_scheduled")),
        "cronSchedule": str(content.get("cron_schedule") or ""),
        "nextScheduledTime": str(content.get("next_scheduled_time") or ""),
        "disabled": as_bool(content.get("disabled")),
        "alert": alert,
        "indexes": spl.indexes_in(query, known_indexes),
    }


def read_all(ctx, max_items):
    """(saved searches as compact dicts, total Splunk reports)."""
    doc = client.rest_get(ctx, LIST_PATH, {"count": max_items})
    found = [compact(n, c, a) for n, c, a in client.entries(doc)]
    return found, client.total_of(doc, len(found))


def list_saved_searches(ctx, name_contains, app, index, alerts_only, scheduled_only, limit):
    limit = clamp(limit, 1, 1000, "limit")
    needle = text(name_contains, "nameContains", required=False).lower()
    app = text(app, "app", required=False)
    index = text(index, "index", required=False)
    found, total = read_all(ctx, MAX_ITEMS)
    items = []
    for item in found:
        if needle and needle not in item["name"].lower():
            continue
        if app and item["app"] != app:
            continue
        if alerts_only and not item["alert"]:
            continue
        if scheduled_only and not item["scheduled"]:
            continue
        if index and not any(fnmatch.fnmatchcase(index, pattern) for pattern in item["indexes"]):
            continue
        items.append(item)
    items.sort(key=lambda i: (i["name"].lower(), i["app"]))
    return {
        "total": len(items),
        "omitted": max(len(items) - limit, 0),
        "read": len(found),
        "complete": total <= len(found),
        "items": items[:limit],
    }


RUN_FIELDS = "_time status result_count run_time alert_actions suppressed sid scheduled_time dispatch_time reason"


def scheduler_runs(ctx, name, since, max_runs, timeout):
    """The scheduler's runs of one saved search, newest first, from scheduler.log (index=_internal)."""
    query = (
        f"search index=_internal sourcetype=scheduler savedsearch_name={spl_string(name)} "
        f"| table {RUN_FIELDS}"
    )
    answer = client.oneshot(ctx, query, since, "now", max_runs, max_time=timeout)
    runs = []
    for row in answer["results"]:
        runs.append(
            {
                "time": row.get("_time") or "",
                "status": row.get("status") or "",
                "resultCount": as_int(row.get("result_count")),
                "runTimeSeconds": float(row["run_time"]) if _number(row.get("run_time")) else None,
                "alertActions": split_list(row.get("alert_actions")),
                "suppressed": as_bool(row.get("suppressed")),
                "sid": row.get("sid") or "",
                "scheduledTime": iso_from_epoch(row.get("scheduled_time")),
                "reason": row.get("reason") or "",
            }
        )
    runs.sort(key=lambda r: epoch_from(r["time"]) or 0, reverse=True)
    return runs, answer["messages"]


def _number(value):
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def get_saved_search(ctx, name, since, max_runs, timeout):
    name = text(name, "name", limit=1024)
    since = splunk_time(since, "since", "-24h")
    max_runs = clamp(max_runs, 1, 1000, "maxRuns")
    try:
        doc = client.rest_get(ctx, f"{LIST_PATH}/{client.segment(name)}")
    except RwError as exc:
        if exc.code == "not_found":
            raise RwError(
                "not_found",
                f"no saved search named {name!r} is visible to this identity; list them with "
                "splunk-saved-searches/list-saved-searches",
            ) from None
        raise
    found = [compact(n, c, a) for n, c, a in client.entries(doc)]
    if not found:
        raise RwError("not_found", f"no saved search named {name!r}")
    runs, messages = scheduler_runs(ctx, name, since, max_runs, timeout)
    statuses = {}
    for run in runs:
        statuses[run["status"]] = statuses.get(run["status"], 0) + 1
    last_alert = next((r for r in runs if r["alertActions"]), None)
    return {
        "savedSearch": found[0],
        "otherApps": [f["app"] for f in found[1:]],
        "runs": {
            "since": since,
            "count": len(runs),
            "byStatus": statuses,
            "lastRun": runs[0]["time"] if runs else None,
            "lastAlert": last_alert["time"] if last_alert else None,
            "items": runs,
            "messages": messages,
        },
    }
