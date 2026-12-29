"""One Table API call to ServiceNow through curl, so a recorded run replays it like any CLI call.

    rows = table(ctx, "incident", query="active=true", fields=["sys_id", "number"])

The instance URL and the Authorization header value reach curl through the environment the runner
materialized (`--variable %SNOW_INSTANCE_URL`, curl 8.3+, expanded by `--expand-url` and
`--expand-header`), so neither appears in a command line and a recorded argv replays on any
instance. `:trim` drops the trailing newline a value read from a file or Secret may carry.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, an ACL's 403),
not_found (404), rate_limited (429), invalid_input (400, 405, 422, a data policy's 403),
unreachable (curl cannot connect, a 5xx), timeout, dependency (no curl) or internal.

How ServiceNow's Table API answers, for whoever changes this client or a caller of it next
------------------------------------------------------------------------------------------
A status code says less than it seems. What a real instance does, and what rw-sut's mock does the
same way (rw-sut docs/servicenow-desk.md; its call grading checks a run against these rules):

200 does not mean "done as asked". A PATCH or PUT answers 200 with the record even when it
  ignored part of the body:
  - a field the table does not have (a typo: `work_note`) is dropped without an error;
  - a field the user's field-level ACL does not let it write is dropped without an error. An
    integration user with work-note rights only gets 200 for {"state": "6", ...}, and the incident
    is still open. A caller that needs a field to change reads it back from the answer (the record
    as it is after the write) and compares; `writes.resolve_incident` does;
  - a value a choice or reference field cannot take (state "42", an unknown group) is dropped;
  - a write that changes nothing (the same value again, a blank journal entry) answers 200 and
    bumps neither sys_mod_count nor sys_updated_on.
  A list GET answers 200 with the rows the user may read: row-level ACLs filter silently, so an
  empty list is not proof that no record matches.
  A journal entry (work_notes, comments) is not in the PATCH's answer at all (the field reads back
  empty): confirm one by reading sys_journal_field, as the writes module does.

403 comes in three kinds, told apart by error.message / error.detail (see `_kind`):
  - "User Not Authorized" / "Failed API level ACL Validation": the user may not read the table at
    all (sys_audit and syslog_transaction are admin-only);
  - "Operation Failed" / "ACL Exception Update|Insert Failed due to security constraints": a
    record-level write ACL refused the whole write, nothing was stored. Also what a write to a
    Closed or Canceled incident (read-only) gets, and what an integration user gets for a POST;
  - "Operation Failed" / "Data Policy Exception: The following fields are mandatory: ...": the
    write lacked a mandatory field (resolving without close_code and close_notes, or with a
    close_code the instance does not know); nothing was stored. That is the caller's input, so it
    is invalid_input, not permission_denied.
404 "No Record found" / "Record doesn't exist or ACL restricts the record retrieval": the record
  may exist and be hidden by a read ACL.
429 "Rate limit exceeded" comes with Retry-After (seconds) and X-RateLimit-Limit, -Reset, -Rule.
  Calling before Retry-After ends extends the window and can lock the user out, so nothing here
  retries a 429 within a run; the caller's next scheduled run is the retry. (The headers are not
  read: curl's argv here is what recorded fixtures replay, and it prints only the body and status.)
5xx and timeouts after a write are ambiguous: the instance may have committed the write and lost
  the answer (a node restart, a proxy timeout, a REST transaction cancelled after the commit).
  `call` marks such errors `details.write_may_have_landed`; a writer must read back before it
  retries, or it posts the same note twice (`ambiguous` below, used by the writes module).
"""

import json
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
PAGE_SIZE = 100
NO_CREDENTIAL = (
    "SNOW_INSTANCE_URL or SNOW_AUTH is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(doc, status):
    error = doc.get("error") if isinstance(doc, dict) else None
    if isinstance(error, dict):
        text = " - ".join(str(error[k]) for k in ("message", "detail") if error.get(k))
        if text:
            return _clip(text)
    return f"ServiceNow answered HTTP {status}"


def _kind(status, message):
    """What a 403 is (see the module docstring): acl_read, acl_write or data_policy; else None."""
    if status != "403":
        return None
    if "Data Policy Exception" in message:
        return "data_policy"
    if "ACL Exception" in message:
        return "acl_write"
    return "acl_read"


def _code(status, message=""):
    if status == "403" and _kind(status, message) == "data_policy":
        return "invalid_input"
    if status in ("401", "403"):
        return "permission_denied"
    return {"404": "not_found", "429": "rate_limited"}.get(status) or (
        "invalid_input" if status in ("400", "405", "422") else "internal"
    )


def call(ctx, method, path, params=None, body=None):
    """(JSON document, response status) of one request to `/api/now/<path>`."""
    query = urllib.parse.urlencode(params or {}, quote_via=urllib.parse.quote)
    url = "{{SNOW_INSTANCE_URL:trim}}/api/now/" + path + (f"?{query}" if query else "")
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME)]
    if method != "GET":
        argv += ["-X", method]
    argv += [
        "--variable",
        "%SNOW_INSTANCE_URL",
        "--variable",
        "%SNOW_AUTH",
        "--expand-url",
        url,
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{SNOW_AUTH:trim}}",
    ]
    if body is not None:
        argv += [
            "-H",
            "Content-Type: application/json",
            "--data",
            json.dumps(body, separators=(",", ":"), sort_keys=True),
        ]
    argv += ["-w", "\n%{http_code}"]
    write = method != "GET"
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError(
            "timeout",
            f"ServiceNow did not answer within {MAX_TIME}s",
            details={"write_may_have_landed": write},
        ) from None
    except FileNotFoundError:
        raise RwError("dependency", "curl is not installed in this runtime") from None
    if result.returncode != 0:
        stderr = _clip(result.stderr or "") or f"curl exited {result.returncode}"
        # curl exits 2 ("variable expansion failure") when --variable names an unset variable.
        if result.returncode == 2 and "variable" in (result.stderr or "").lower():
            raise RwError("permission_denied", NO_CREDENTIAL)
        if result.returncode == 127:
            raise RwError("dependency", stderr)
        if result.returncode == 28:
            # curl gave up waiting: a write may have committed on the instance all the same
            raise RwError("timeout", stderr, details={"write_may_have_landed": write})
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    if status.startswith("5"):
        # A 5xx after a write does not say the write failed: the instance may have committed it
        # and lost the answer. A writer reads back before it retries (`ambiguous`).
        raise RwError(
            "unreachable",
            f"ServiceNow answered HTTP {status}",
            details={"status": int(status), "write_may_have_landed": write},
        )
    try:
        doc = json.loads(raw)
    except ValueError:
        if status in ("401", "403"):
            raise RwError("permission_denied", f"ServiceNow answered HTTP {status}") from None
        raise RwError(
            "internal", f"ServiceNow answered HTTP {status} with a body that is not JSON"
        ) from None
    if not status.startswith("2"):
        message = _message(doc, status)
        details = {"status": int(status or 0)}
        if _kind(status, message):
            details["kind"] = _kind(status, message)
        hint = None
        if status == "429":
            hint = "wait for the instance's Retry-After before calling again; this run does not retry"
        elif details.get("kind") == "acl_write":
            hint = ("a write ACL refused it: the user lacks write on this record, or the incident is "
                    "Closed or Canceled (read-only)")
        raise RwError(_code(status, message), message, hint=hint, details=details)
    if not isinstance(doc, dict) or "result" not in doc:
        raise RwError("internal", "ServiceNow's answer has no result")
    return doc["result"], status


def ambiguous(error):
    """True for a failed write that may have landed all the same (a 5xx or a timeout): read back
    before retrying it."""
    return isinstance(error, RwError) and bool((error.details or {}).get("write_may_have_landed"))


def rows(ctx, table, query="", fields=(), limit=PAGE_SIZE, offset=0, display="all"):
    """One page of a table: a list of records."""
    params = {
        "sysparm_display_value": display,
        "sysparm_limit": str(limit),
        "sysparm_offset": str(offset),
    }
    if query:
        params["sysparm_query"] = query
    if fields:
        params["sysparm_fields"] = ",".join(fields)
    result, _ = call(ctx, "GET", f"table/{table}", params)
    if not isinstance(result, list):
        raise RwError("internal", f"ServiceNow's {table} answer is not a list")
    return result


def paged(ctx, table, query="", fields=(), max_pages=10, display="all", page_size=PAGE_SIZE):
    """Every record of a query, `page_size` at a time, at most `max_pages` pages."""
    out = []
    for page in range(max_pages):
        batch = rows(ctx, table, query, fields, page_size, page * page_size, display)
        out.extend(batch)
        if len(batch) < page_size:
            break
    return out


def patch(ctx, table, sys_id, body):
    """PATCH one record; returns it (display values `all`) as it is after the write. A 200 does
    not mean every field in `body` was stored (see the module docstring): compare the answer, or
    read a journal entry back, when it matters."""
    result, _ = call(
        ctx, "PATCH", f"table/{table}/{sys_id}", {"sysparm_display_value": "all"}, body
    )
    if not isinstance(result, dict):
        raise RwError("internal", f"ServiceNow's {table} update answer is not a record")
    return result
