"""add-work-note, add-comment and resolve-incident: the writes, and the objects they report (D147)."""

import hashlib
import re
import uuid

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
    newest journal row of that element by this connection user. The object's id is that row's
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


def _note_matches(ctx, sys_id, who, operation):
    query = (
        f"element_id={sys_id}^element=work_notes^sys_created_by={who}"
        f"^valueLIKE[runwhen-work-note:{operation}:"
    )
    return client.rows(
        ctx,
        "sys_journal_field",
        query,
        ["sys_id", "value", "sys_created_by", "element_id", "element"],
        2,
        display="false",
    )


def _correlated_note(rows, sys_id, who, text, operation):
    marker = f"[runwhen-work-note:{operation}:"
    matches = [r for r in rows if marker in value(r, "value")]
    if len(matches) != 1:
        return None
    row = matches[0]
    if (
        value(row, "value") != text
        or value(row, "sys_created_by") != who
        or value(row, "element_id") != sys_id
        or value(row, "element") != "work_notes"
        or not re.fullmatch(r"[0-9a-f]{32}", value(row, "sys_id"))
    ):
        return None
    return value(row, "sys_id")


def add_work_note(ctx, id, text, operation_id=""):
    """Append a correlated internal note; a visible matching operation reconciles a retry.

    A missing readback is an ambiguous append, never an invitation to retry automatically.
    ServiceNow journal visibility can lag, so the preflight cannot guarantee exactly once.
    """
    text = _text(text)
    if not isinstance(id, str) or not re.fullmatch(r"(?:[0-9a-f]{32}|INC[0-9]+)", id):
        raise RwError("invalid_input", "id must be an incident sys_id or INC number")
    if not isinstance(operation_id, str) or len(operation_id) > 512:
        raise RwError("invalid_input", "operationId must be a string of at most 512 characters")
    who = principal(getattr(getattr(ctx, "settings", None), "principal", ""))
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9_.@+-]+", who):
        raise RwError("invalid_input", "add-work-note needs the connection's exact user name")
    operation = hashlib.sha256((operation_id or uuid.uuid4().hex).encode()).hexdigest()
    digest = hashlib.sha256(text.encode()).hexdigest()
    posted = _text(f"{text}\n\n[runwhen-work-note:{operation}:{digest}]")
    sys_id = sys_id_of(ctx, id)
    if not re.fullmatch(r"[0-9a-f]{32}", sys_id):
        raise RwError("invalid_input", "incident lookup returned an invalid sys_id")
    if operation_id:
        rows = _note_matches(ctx, sys_id, who, operation)
        if rows:
            journal_id = _correlated_note(rows, sys_id, who, posted, operation)
            if journal_id is None:
                raise RwError(
                    "invalid_input",
                    "operationId already exists with conflicting or ambiguous journal content",
                )
            return [
                _object(
                    "servicenow/work_note",
                    journal_id,
                    f"Work note added to {id}",
                    "created",
                    sys_id,
                )
            ]
    client.patch(ctx, "incident", sys_id, {"work_notes": posted})
    try:
        rows = _note_matches(ctx, sys_id, who, operation)
    except RwError as exc:
        ctx.error(
            exc.code,
            "the work note was appended but its correlation could not be read; inspect ServiceNow before retrying",
        )
        return []
    journal_id = _correlated_note(rows, sys_id, who, posted, operation)
    if journal_id is None:
        ctx.error(
            "internal",
            "the work note was appended but its journal correlation is absent or ambiguous; inspect ServiceNow before retrying",
        )
        return []
    return [
        _object("servicenow/work_note", journal_id, f"Work note added to {id}", "created", sys_id)
    ]


def add_comment(ctx, id, text):
    """Append customer text without internal markers; never claim an unrelated journal row.

    There is no vendor idempotency key for comments. An ambiguous result needs human
    reconciliation, and the conversation declares itself non-idempotent.
    """
    text = _text(text)
    sys_id = sys_id_of(ctx, id)
    who = principal(getattr(getattr(ctx, "settings", None), "principal", ""))
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9_.@+-]+", who):
        raise RwError("invalid_input", "Customer comments need the connection's exact user name")

    def inventory():
        return client.rows(
            ctx,
            "sys_journal_field",
            f"element_id={sys_id}^element=comments^sys_created_by={who}"
            "^ORDERBYDESCsys_created_on^ORDERBYDESCsys_id",
            ["sys_id", "element_id", "element", "value", "sys_created_by"],
            101,
            display="false",
        )

    before = inventory()
    if len(before) > 100 or any(
        not re.fullmatch(r"[0-9a-f]{32}", value(row, "sys_id")) for row in before
    ):
        raise RwError(
            "permission_denied",
            "Complete bounded comment inventory unavailable; inspect before appending",
        )
    previous_ids = {value(row, "sys_id") for row in before}
    client.patch(ctx, "incident", sys_id, {"comments": text})
    try:
        found = inventory()
    except RwError as exc:
        ctx.error(exc.code, "Comment append could not be reconciled; inspect before retrying")
        return []
    if len(found) > 100:
        ctx.error("internal", "Comment inventory exceeded its bound; inspect before retrying")
        return []
    matches = [
        row
        for row in found
        if value(row, "sys_id") not in previous_ids
        and value(row, "element_id") == sys_id
        and value(row, "element") == "comments"
        and value(row, "value") == text
        and value(row, "sys_created_by") == who
        and re.fullmatch(r"[0-9a-f]{32}", value(row, "sys_id"))
    ]
    if len(matches) != 1:
        ctx.error("internal", "Comment append is absent or ambiguous; inspect before retrying")
        return []
    return [
        _object(
            "servicenow/comment",
            value(matches[0], "sys_id"),
            "Customer comment added",
            "created",
            sys_id,
        )
    ]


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
