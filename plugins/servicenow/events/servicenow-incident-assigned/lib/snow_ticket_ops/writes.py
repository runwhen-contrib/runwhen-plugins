"""add-work-note, add-comment and resolve-incident: the writes, and the objects they report (D147)."""

from . import client
from .errors import RwError
from .records import principal, record_url, sys_id_of, value

MAX_TEXT = 65000
STATE_RESOLVED = "6"


def _object(kind, id, title, action, sys_id, state=None):
    out = {"kind": kind, "id": id, "title": title[:512], "action": action}
    url = record_url(sys_id)
    if url:
        out["url"] = url
    if state:
        out["state"] = state
    return out


def _text(text):
    if not isinstance(text, str) or not text.strip():
        raise RwError("invalid_input", "text must be a non-empty string")
    if len(text) > MAX_TEXT:
        raise RwError("invalid_input", f"text must be at most {MAX_TEXT} characters")
    return text


def add_journal_entry(ctx, id, text, element, kind, label):
    """PATCH the incident's `work_notes` or `comments`, then read back the entry it created: the
    newest journal row of that element by this integration user. The object's id is that row's
    sys_id. When the row cannot be read back (an ACL on sys_journal_field) the write stands, the
    run is partial and no object is reported."""
    text = _text(text)
    sys_id = sys_id_of(ctx, id)
    record = client.patch(ctx, "incident", sys_id, {element: text})
    number = value(record, "number") or sys_id
    query = f"element_id={sys_id}^element={element}"
    who = principal()
    if who:
        query += f"^sys_created_by={who}"
    found = client.rows(
        ctx,
        "sys_journal_field",
        query + "^ORDERBYDESCsys_created_on^ORDERBYDESCsys_id",
        ["sys_id", "sys_created_on"],
        1,
        display="false",
    )
    if not found:
        ctx.error(
            "internal",
            f"the {label.lower()} was posted to {number} but its journal entry could not be read back",
        )
        return []
    return [
        _object(kind, value(found[0], "sys_id"), f"{label} added to {number}", "created", sys_id)
    ]


def add_work_note(ctx, id, text):
    return add_journal_entry(ctx, id, text, "work_notes", "servicenow/work_note", "Work note")


def add_comment(ctx, id, text):
    return add_journal_entry(ctx, id, text, "comments", "servicenow/comment", "Customer comment")


def resolve_incident(ctx, id, close_code, close_notes):
    for name, text in (("close_code", close_code), ("close_notes", close_notes)):
        if not isinstance(text, str) or not text.strip():
            raise RwError("invalid_input", f"{name} must be a non-empty string")
    sys_id = sys_id_of(ctx, id)
    record = client.patch(
        ctx,
        "incident",
        sys_id,
        {"state": STATE_RESOLVED, "close_code": close_code, "close_notes": close_notes},
    )
    state = record.get("state")
    shown = state.get("display_value") if isinstance(state, dict) else None
    number = value(record, "number") or sys_id
    return [
        _object(
            "servicenow/incident",
            sys_id,
            f"{number} resolved",
            "closed",
            sys_id,
            shown or "Resolved",
        )
    ]
