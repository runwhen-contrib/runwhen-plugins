"""One Table API call to ServiceNow through curl, so a recorded run replays it like any CLI call.

    rows = table(ctx, "incident", query="active=true", fields=["sys_id", "number"])

The instance URL and the Authorization header value reach curl through the environment the runner
materialized (`--variable %SNOW_INSTANCE_URL`, curl 8.3+, expanded by `--expand-url` and
`--expand-header`), so neither appears in a command line and a recorded argv replays on any
instance. `:trim` drops the trailing newline a value read from a file or Secret may carry.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found
(404), rate_limited (429), invalid_input (400, 405, 422), unreachable (curl cannot connect, a
5xx), timeout, dependency (no curl) or internal.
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


def _code(status):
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
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"ServiceNow did not answer within {MAX_TIME}s") from None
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
            raise RwError("timeout", stderr)
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    if status.startswith("5"):
        raise RwError("unreachable", f"ServiceNow answered HTTP {status}")
    try:
        doc = json.loads(raw)
    except ValueError:
        if status in ("401", "403"):
            raise RwError("permission_denied", f"ServiceNow answered HTTP {status}") from None
        raise RwError(
            "internal", f"ServiceNow answered HTTP {status} with a body that is not JSON"
        ) from None
    if not status.startswith("2"):
        raise RwError(_code(status), _message(doc, status), details={"status": int(status or 0)})
    if not isinstance(doc, dict) or "result" not in doc:
        raise RwError("internal", "ServiceNow's answer has no result")
    return doc["result"], status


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
    """PATCH one record; returns it (display values `all`)."""
    result, _ = call(
        ctx, "PATCH", f"table/{table}/{sys_id}", {"sysparm_display_value": "all"}, body
    )
    if not isinstance(result, dict):
        raise RwError("internal", f"ServiceNow's {table} update answer is not a record")
    return result
