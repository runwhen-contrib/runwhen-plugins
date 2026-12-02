"""default-filter: skip stale or critical incidents, add the CI and its recent changes to the rest."""

from . import client
from .errors import RwError
from .records import ago, display, moment, value

RECENT_CHANGES = 5
CHANGE_LOOKBACK_DAYS = 7
CHANGE_FIELDS = ["number", "short_description", "state", "start_date"]


def _age_days(now, payload):
    opened = payload.get("opened_at") or payload.get("sys_created_on")
    if not opened:
        return None
    return (now - moment(opened)).total_seconds() / 86400


def default_filter(ctx, event, max_age_days, skip_priorities):
    """An rw.filter.v1 decision: skip when the incident is older than `max_age_days` or its priority
    is in `skip_priorities`; else accept with the CI and up to five change requests on that CI in
    the last seven days."""
    if not isinstance(event, dict) or not isinstance(event.get("payload"), dict):
        raise RwError("invalid_input", "event must be an rw.events.v1 envelope with a payload")
    if max_age_days < 0:
        raise RwError("invalid_input", "maxAgeDays must not be negative")
    payload = event["payload"]
    number = (event.get("subject") or {}).get("external_id") or payload.get("number") or "incident"
    now = ctx.now()
    try:
        age = _age_days(now, payload)
    except ValueError:
        raise RwError(
            "invalid_input", "the event's opened_at is not a ServiceNow timestamp"
        ) from None
    if age is not None and age > max_age_days:
        return {
            "decision": "skip",
            "reason": f"{number} was opened {int(age)} days ago, more than the {max_age_days}-day limit",
        }
    priority = (event.get("match") or {}).get("priority") or payload.get("priority") or ""
    if priority in skip_priorities:
        return {"decision": "skip", "reason": f"{number} has priority {priority}, which is skipped"}
    ci = payload.get("cmdb_ci") or {}
    changes = []
    if ci.get("sys_id"):
        since = ago(now, days=CHANGE_LOOKBACK_DAYS)
        rows = client.rows(
            ctx,
            "change_request",
            f"cmdb_ci={ci['sys_id']}^sys_created_on>{since}^ORDERBYDESCsys_created_on",
            CHANGE_FIELDS,
            RECENT_CHANGES,
        )
        changes = [
            {
                "number": value(r, "number"),
                "short_description": value(r, "short_description"),
                "state": display(r, "state"),
                "start_date": value(r, "start_date"),
            }
            for r in rows
        ]
    return {
        "decision": "accept",
        "context": {"ci": ci.get("name") or "", "recent_changes": changes},
    }
