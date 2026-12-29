"""add-work-note, add-comment and resolve-incident: the writes, and the objects they report (D147).

What a write's answer means on ServiceNow (client.py's docstring has the whole list):
  - 200 is not proof. Field ACLs, unknown fields and impossible values are dropped without an
    error, and a journal entry never shows in the PATCH's answer. So a journal write is confirmed
    by reading sys_journal_field back, and resolve-incident checks the state in the answer.
  - A 5xx or a timeout after the PATCH is ambiguous (`client.ambiguous`): the instance may have
    stored the write and lost the answer. Each write reads back before it reports a failure, so
    the caller is told "it landed" or "it did not land, safe to retry", never left to guess and
    post a duplicate note.
  - A 403 "ACL Exception Update Failed" stored nothing (no write right on the record, or the
    incident is Closed or Canceled); a 403 "Data Policy Exception" stored nothing either (a
    mandatory field was missing or unknown) and comes back as invalid_input.
"""

import hashlib
import re
import uuid

from . import client
from .errors import RwError
from .records import principal, record_url, sys_id_of, value

MAX_TEXT = 65000
STATE_RESOLVED = "6"
RESOLVED_STATES = ("6", "7")      # Resolved, Closed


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
    query = f"element_id={sys_id}^element={element}"
    who = principal()
    if who:
        query += f"^sys_created_by={who}"

    def newest():
        # The user's newest entries of that element, with their text: the one this write made is
        # the one whose text is ours (a 200 can store nothing, see the module docstring).
        rows = client.rows(
            ctx,
            "sys_journal_field",
            query + "^ORDERBYDESCsys_created_on^ORDERBYDESCsys_id",
            ["sys_id", "sys_created_on", "value"],
            5,
            display="false",
        )
        return [r for r in rows if value(r, "value") == text]

    try:
        record = client.patch(ctx, "incident", sys_id, {element: text})
    except RwError as exc:
        if not client.ambiguous(exc):
            raise
        # The answer was lost: the entry may be stored. An entry with the same text found now
        # counts as this one (with no marker, an identical earlier entry cannot be told apart).
        found = newest()
        if not found:
            raise RwError(
                exc.code,
                f"{exc.message}; a readback found no such {label.lower()}, so it did not land "
                "(safe to retry)",
                details=exc.details,
            ) from None
        return [_object(kind, value(found[0], "sys_id"), f"{label} added to {sys_id}", "created", sys_id)]
    number = value(record, "number") or sys_id
    found = newest()
    if not found:
        ctx.error(
            "internal",
            f"ServiceNow answered 200 for the {label.lower()} on {number} but no entry with its text "
            "could be read back: a field ACL may have dropped it (a 200 that stores nothing), or "
            "sys_journal_field is not readable; inspect before retrying",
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
    try:
        record = client.patch(ctx, "incident", sys_id, {"work_notes": posted})
    except RwError as exc:
        if not client.ambiguous(exc):
            raise
        # The answer was lost (a 5xx or a timeout): the note may be stored. Its marker says.
        journal_id = _correlated_note(
            _note_matches(ctx, sys_id, who, operation), sys_id, who, posted, operation
        )
        if journal_id is None:
            raise RwError(
                exc.code,
                f"{exc.message}; a readback found no note with this operation's marker, so it did "
                "not land (retrying with the same operationId is safe)",
                details=exc.details,
            ) from None
        return [
            _object(
                "servicenow/work_note",
                journal_id,
                f"Work note added to {id} (its answer was lost; the readback found it)",
                "created",
                sys_id,
            )
        ]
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
        if not rows and value(record, "sys_updated_by") not in ("", who):
            # A 200 whose record this user did not update: a field ACL dropped work_notes (the
            # connection user lacks write on incident.work_notes), so nothing was stored.
            ctx.error(
                "permission_denied",
                "ServiceNow answered 200 but stored no work note: the connection user may not "
                "write incident.work_notes (a field ACL drops it without an error)",
            )
            return []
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
    lost = None
    try:
        client.patch(ctx, "incident", sys_id, {"comments": text})
    except RwError as exc:
        if not client.ambiguous(exc):
            raise
        lost = exc  # the answer was lost; the inventory below says whether the comment landed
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
    if lost is not None and not matches:
        raise RwError(
            lost.code,
            f"{lost.message}; a readback found no new comment, so it did not land (safe to retry)",
            details=lost.details,
        )
    if len(matches) != 1:
        # After a 200 this is usually a field ACL that dropped `comments` (a 200 that stores nothing)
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
    try:
        record = client.patch(
            ctx,
            "incident",
            sys_id,
            {"state": STATE_RESOLVED, "close_code": close_code, "close_notes": close_notes},
        )
    except RwError as exc:
        if not client.ambiguous(exc):
            raise  # incl. 403 Data Policy Exception (invalid_input): an unknown close_code
        # The answer was lost: read the incident to see whether the resolve was stored.
        found = client.rows(
            ctx, "incident", f"sys_id={sys_id}", ["sys_id", "number", "state", "close_code"], 1
        )
        if not found or value(found[0], "state") not in RESOLVED_STATES:
            raise RwError(
                exc.code,
                f"{exc.message}; a readback shows the incident is not resolved, so it did not land "
                "(safe to retry)",
                details=exc.details,
            ) from None
        record = found[0]
    if value(record, "state") not in RESOLVED_STATES:
        # 200, yet not resolved: field ACLs dropped state and the close fields (an integration
        # user with work-note rights only), or a business rule refused the state silently.
        state = record.get("state")
        shown = (state.get("display_value") if isinstance(state, dict) else state) or "unchanged"
        ctx.error(
            "permission_denied",
            f"ServiceNow answered 200 but {value(record, 'number') or sys_id} is still {shown}: "
            "the connection user may not set state, close_code or close_notes on incidents "
            "(field ACLs drop them without an error)",
        )
        return []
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
