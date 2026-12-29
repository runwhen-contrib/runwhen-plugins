"""The incident fields the platform reads, and the payload and envelope built from them."""

import os
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from . import client
from .errors import RwError

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
TIME_PATTERN = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
SYS_ID = re.compile(r"^[0-9a-f]{32}$")
CURSOR_SEPARATOR = "|"
TERMINAL_STATES = ("Resolved", "Closed", "Canceled")
JOURNAL_ELEMENTS = ("comments", "work_notes")
INCIDENT_FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "description",
    "state",
    "priority",
    "category",
    "assignment_group",
    "assigned_to",
    "caller_id",
    "cmdb_ci",
    "opened_at",
    "sys_created_on",
    "sys_updated_on",
    "sys_updated_by",
    "sys_mod_count",
    "close_code",
    "close_notes",
]
JOURNAL_FIELDS = ["sys_id", "element", "element_id", "value", "sys_created_on", "sys_created_by"]
PRINCIPAL_ENV = "SNOW_USERNAME"
JOURNAL_CHUNK = 50  # incidents per journal query: keeps the URL short
# Characters of an event's `resolution`. It repeats close_code and close_notes, which stay whole in
# the payload; a poll returns up to 500 envelopes in one output, which the SDK caps at 256 KiB.
RESOLUTION_LIMIT = 2000


def stamp(moment):
    """A ServiceNow UTC timestamp (YYYY-MM-DD HH:MM:SS)."""
    return moment.astimezone(UTC).strftime(TIME_FORMAT)


def moment(text):
    """The aware UTC datetime of a ServiceNow timestamp."""
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=UTC)


def check_cursor(cursor):
    if not TIME_PATTERN.match(cursor):
        raise RwError(
            "invalid_input",
            f"cursor must be a UTC timestamp like 2026-12-01 09:30:00, got {cursor!r}",
        )


def parse_cursor(cursor):
    """(time, sys_id) of an update-time poll cursor. `2026-12-01 09:30:00` reads from that second
    on, the second included; `2026-12-01 09:30:00|<sys_id>` (written since 3.1.1) reads the rest of
    that second after that record, then everything newer. A sys_id is 32 lowercase hex digits."""
    time, sep, sys_id = cursor.partition(CURSOR_SEPARATOR)
    if not TIME_PATTERN.match(time) or (sep and not SYS_ID.match(sys_id)):
        raise RwError(
            "invalid_input",
            "cursor must be a UTC timestamp like 2026-12-01 09:30:00, optionally followed by "
            f"|<sys_id>, got {cursor!r}",
        )
    return time, sys_id


def ago(now, **delta):
    return stamp(now - timedelta(**delta))


def value(row, name):
    """The raw value of a field of a record read with sysparm_display_value=all."""
    field = row.get(name)
    if isinstance(field, dict):
        field = field.get("value")
    return "" if field is None else str(field)


def display(row, name):
    """The display value of such a field (what a person sees: In Progress, DB-Ops)."""
    field = row.get(name)
    if isinstance(field, dict):
        field = field.get("display_value")
    return "" if field is None else str(field)


def principal(override=""):
    """The connection user's name: the connection's SNOW_USERNAME, else the optional input a
    recorded run passes."""
    return os.environ.get(PRINCIPAL_ENV) or (override or "")


def is_terminal(state):
    return state in TERMINAL_STATES


def instance_url():
    return (os.environ.get("SNOW_INSTANCE_URL") or "").strip().rstrip("/")


def record_url(sys_id):
    base = instance_url()
    return f"{base}/incident.do?sys_id={sys_id}" if base else None


def journal_entries(rows):
    return [
        {
            "sys_id": value(r, "sys_id"),
            "element": value(r, "element"),
            "value": value(r, "value"),
            "sys_created_on": value(r, "sys_created_on"),
            "sys_created_by": value(r, "sys_created_by"),
        }
        for r in rows
    ]


def fetch_journal(ctx, sys_ids, per_incident):
    """{incident sys_id: newest `per_incident` comments and work notes, newest first}."""
    out = {sys_id: [] for sys_id in sys_ids}
    for start in range(0, len(sys_ids), JOURNAL_CHUNK):
        chunk = sys_ids[start : start + JOURNAL_CHUNK]
        query = (
            f"element_idIN{','.join(chunk)}^elementIN{','.join(JOURNAL_ELEMENTS)}"
            "^ORDERBYDESCsys_created_on^ORDERBYDESCsys_id"
        )
        size = min(client.PAGE_SIZE, len(chunk) * per_incident)
        pages = -(-len(chunk) * per_incident // size)
        found = client.paged(
            ctx, "sys_journal_field", query, JOURNAL_FIELDS, min(pages, 3), "false", size
        )
        for row in found:
            bucket = out.get(value(row, "element_id"))
            if bucket is not None and len(bucket) < per_incident:
                bucket.append(row)
    return {sys_id: journal_entries(rows) for sys_id, rows in out.items()}


def payload(row, journal):
    """The incident as get-incident returns it and the trigger events carry it."""
    ci = value(row, "cmdb_ci")
    return {
        "sys_id": value(row, "sys_id"),
        "number": value(row, "number"),
        "short_description": value(row, "short_description"),
        "description": value(row, "description"),
        "state": display(row, "state"),
        "priority": display(row, "priority"),
        "category": value(row, "category"),
        "assignment_group": display(row, "assignment_group"),
        "assigned_to": display(row, "assigned_to"),
        "caller": display(row, "caller_id"),
        "cmdb_ci": {"sys_id": ci, "name": display(row, "cmdb_ci")} if ci else None,
        "opened_at": value(row, "opened_at"),
        "sys_created_on": value(row, "sys_created_on"),
        "sys_updated_on": value(row, "sys_updated_on"),
        "sys_updated_by": value(row, "sys_updated_by"),
        "sys_mod_count": int(value(row, "sys_mod_count") or 0),
        "close_code": value(row, "close_code"),
        "close_notes": value(row, "close_notes"),
        "journal": journal,
    }


def resolution(doc):
    """How a terminal incident was closed, as text: its state, close code and close notes, cut to
    RESOLUTION_LIMIT characters. None when the incident is not Resolved, Closed or Canceled, or has
    neither a close code nor close notes. RunWhen's learning runs take a closed event's `resolution`
    as the case's reference answer; they do not read close_code or close_notes."""
    if not is_terminal(doc["state"]) or not (doc["close_code"] or doc["close_notes"]):
        return None
    lines = [f"State: {doc['state']}"]
    if doc["close_code"]:
        lines.append(f"Close code: {doc['close_code']}")
    if doc["close_notes"]:
        lines.append(f"Close notes: {doc['close_notes']}")
    text = "\n".join(lines)
    if len(text) <= RESOLUTION_LIMIT:
        return text
    return text[: RESOLUTION_LIMIT - 1].rstrip() + "…"


def version(updated_on, mod_count):
    """A monotonic string per record: the update time, then the modification count."""
    return f"{updated_on}#{int(mod_count):06d}"


def incident_event(doc, kind, who, ver=None, extra=None, instance=""):
    """A D144 envelope for an incident payload. `self` is true when the connection user made
    the last change."""
    body = dict(doc)
    host = urlsplit(instance_url() or instance).hostname
    if not host:
        raise RwError(
            "invalid_input", "A canonical instance is required for incident conversation keys"
        )
    body["instance"] = host.lower()
    body["keyFields"] = {"instance": host.lower(), "sys_id": doc["sys_id"]}
    if extra:
        body.update(extra)
    closed_as = resolution(doc)
    if closed_as:
        body["resolution"] = closed_as
    return {
        "subject": {
            "type": "incident",
            "key": host.lower() + "/" + doc["sys_id"],
            "external_id": doc["number"],
            "title": doc["short_description"][:512],
            "state": doc["state"],
        },
        "kind": kind,
        "self": bool(who) and doc["sys_updated_by"] == who,
        "version": ver or version(doc["sys_updated_on"], doc["sys_mod_count"]),
        "match": {
            "assignment_group": doc["assignment_group"],
            "priority": doc["priority"],
            "category": doc["category"],
        },
        "payload": body,
    }


def incident_row(ctx, id):
    """One incident record by sys_id or number."""
    if not isinstance(id, str) or not id.strip():
        raise RwError("invalid_input", "id must be an incident sys_id or number")
    id = id.strip()
    if SYS_ID.match(id):
        row, _ = client.call(
            ctx,
            "GET",
            f"table/incident/{id}",
            {"sysparm_display_value": "all", "sysparm_fields": ",".join(INCIDENT_FIELDS)},
        )
        return row
    found = client.rows(ctx, "incident", f"number={id}", INCIDENT_FIELDS, 1)
    if not found:
        raise RwError("not_found", f"no incident {id}")
    return found[0]


def sys_id_of(ctx, id):
    """The sys_id for an incident id given as a sys_id or a number."""
    if isinstance(id, str) and SYS_ID.match(id.strip()):
        return id.strip()
    if not isinstance(id, str) or not id.strip():
        raise RwError("invalid_input", "id must be an incident sys_id or number")
    found = client.rows(ctx, "incident", f"number={id.strip()}", ["sys_id"], 1, display="false")
    if not found:
        raise RwError("not_found", f"no incident {id.strip()}")
    return value(found[0], "sys_id")
