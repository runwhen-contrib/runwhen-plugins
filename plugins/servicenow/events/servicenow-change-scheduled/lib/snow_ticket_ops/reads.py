"""get-incident, get-incident-event and list-assignment-groups."""

from . import client
from .records import (
    INCIDENT_FIELDS,
    fetch_journal,
    incident_event,
    incident_row,
    is_terminal,
    payload,
    principal,
    value,
)

GET_JOURNAL = 10
EVENT_JOURNAL = 5


def get_incident(ctx, id):
    row = incident_row(ctx, id)
    sys_id = value(row, "sys_id")
    return payload(row, fetch_journal(ctx, [sys_id], GET_JOURNAL)[sys_id])


def get_incident_event(ctx, id, who=""):
    """The refetch for incident.updated: one envelope for the incident as it is now."""
    row = incident_row(ctx, id)
    sys_id = value(row, "sys_id")
    doc = payload(row, fetch_journal(ctx, [sys_id], EVENT_JOURNAL)[sys_id])
    kind = "closed" if is_terminal(doc["state"]) else "updated"
    return [incident_event(doc, kind, principal(who), instance=getattr(getattr(ctx, "settings", None), "instance", ""))]


def list_assignment_groups(ctx, max_pages):
    rows = client.paged(
        ctx, "sys_user_group", "active=true^ORDERBYname", ["name"], max_pages, display="false"
    )
    names = {value(r, "name") for r in rows if value(r, "name")}
    return sorted(names, key=str.casefold)


__all__ = ["INCIDENT_FIELDS", "get_incident", "get_incident_event", "list_assignment_groups"]
