"""One GET to the Netcool/OMNIbus ObjectServer HTTP REST interface through curl, so a recorded run replays it
like any CLI call.

    rowset = table(ctx, "alerts.status", filter="Severity >= 4", collist=["Serial", "Node"])
    rowset = table(ctx, "alerts.status", key="12510:NCOMS")         # GET .../alerts/status/kf/12510%3ANCOMS

The interface URL (scheme, host and port plus /objectserver/restapi) and the Authorization header value reach
curl through the environment the runner materialized (`--variable %NETCOOL_OBJECTSERVER_URL
--variable %NETCOOL_AUTH`, curl 8.3+, expanded by `--expand-url` and `--expand-header`), so neither appears
in a command line and a recorded argv replays against any ObjectServer. `:trim` drops a trailing newline.
Query values are percent-encoded, so a `{{` in an input can never become a curl variable reference.

Only GET is ever sent: the table collection and row element GETs are reads, and this plugin has no writes.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found (404),
rate_limited (429), invalid_input (400, 405, 406, 409, 413, 415, 422), internal (a 500 that carries the
ObjectServer's error message, an answer that is not a rowset), unreachable (curl cannot connect, a 5xx
without a message), timeout or dependency (no curl). `details.status` carries the HTTP status.
"""

import json
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
NO_CREDENTIAL = (
    "NETCOOL_OBJECTSERVER_URL or NETCOOL_AUTH is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)
QUERY_ORDER = ("collist", "filter", "orderby")


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def message(doc, status):
    """The ObjectServer's error payload ({"statusCode", "message", "moreInfo"}) as one line; a bare
    {"error": "..."} is read too."""
    if isinstance(doc, dict):
        parts = [str(doc.get(k) or "").strip() for k in ("message", "moreInfo")]
        if not any(parts) and isinstance(doc.get("error"), str):
            parts = [doc["error"].strip()]
        text = ": ".join(p for p in parts if p)
        if text:
            return _clip(text)
    return f"the ObjectServer answered HTTP {status}"


def code_for(status):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "406", "409", "413", "415", "422"):
        return "invalid_input"
    return "internal"


def split_table(name):
    """("alerts", "status") from "alerts.status"; RwError(invalid_input) for anything else."""
    parts = str(name or "").strip().split(".")
    if len(parts) != 2 or not all(NAME.match(p) for p in parts):
        raise RwError("invalid_input", f"a table is <database>.<table>, e.g. alerts.status; got {name!r}")
    return parts[0], parts[1]


def url_for(table_name, params=None, key=None):
    """The --expand-url template for /<database>/<table>[/kf/<key>]?collist=&filter=&orderby=."""
    database, table = split_table(table_name)
    path = f"/{database}/{table}"
    if key is not None:
        path += "/kf/" + urllib.parse.quote(str(key), safe="")
    pairs = []
    params = dict(params or {})
    for name in QUERY_ORDER:
        value = params.pop(name, None)
        if value not in (None, ""):
            pairs.append((name, str(value)))
    pairs += [(k, str(v)) for k, v in sorted(params.items()) if v not in (None, "")]
    query = urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote, safe="")
    return "{{NETCOOL_OBJECTSERVER_URL:trim}}" + path + (f"?{query}" if query else "")


def argv_for(table_name, params=None, key=None):
    return [
        "curl",
        "-sS",
        "--max-time",
        str(MAX_TIME),
        "--variable",
        "%NETCOOL_OBJECTSERVER_URL",
        "--variable",
        "%NETCOOL_AUTH",
        "--expand-url",
        url_for(table_name, params, key),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{NETCOOL_AUTH:trim}}",
        "-w",
        "\n%{http_code}",
    ]


def table(ctx, table_name, filter="", collist=(), orderby="", key=None):
    """The rowset of one GET: {osname, dbname, tblname, affectedRows, coldesc, rows}."""
    params = {
        "collist": ",".join(collist) if not isinstance(collist, str) else collist,
        "filter": filter,
        "orderby": orderby,
    }
    argv = argv_for(table_name, params, key)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"the ObjectServer did not answer within {MAX_TIME}s") from None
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
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        doc = None
    if not status.startswith("2"):
        details = {"status": int(status) if status.isdigit() else 0}
        if status.startswith("5"):
            if isinstance(doc, dict) and (doc.get("message") or doc.get("error")):
                raise RwError("internal", message(doc, status), details=details)
            raise RwError("unreachable", f"the ObjectServer answered HTTP {status}", details=details)
        if status == "401":
            raise RwError(
                "permission_denied",
                f"the ObjectServer refused the user name or password (HTTP 401): {message(doc, status)}",
                details=details,
            )
        raise RwError(code_for(status), message(doc, status), details=details)
    if doc is None:
        raise RwError("internal", f"the ObjectServer answered HTTP {status} with a body that is not JSON")
    rowset = doc.get("rowset") if isinstance(doc, dict) else None
    if not isinstance(rowset, dict) or not isinstance(rowset.get("rows", []), list):
        raise RwError("internal", "the ObjectServer's answer has no rowset")
    rowset.setdefault("rows", [])
    rowset.setdefault("coldesc", [])
    return rowset
