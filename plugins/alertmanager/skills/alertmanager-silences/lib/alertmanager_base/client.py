"""One Alertmanager API v2 read through curl, so a recorded run replays it like any CLI call.

    alerts = get(ctx, "alerts", [("filter", 'alertname="GPUXidError"'), ("silenced", "false")])
    status = get(ctx, "status")

The server URL (scheme, host and any path prefix) and the Authorization header line reach curl
through the environment the runner materialized (`--variable %ALERTMANAGER_URL --variable
%ALERTMANAGER_AUTH_HEADER`, curl 8.3+, expanded by `--expand-url` and `--expand-header`), so neither
appears in a command line and a recorded argv replays against any server. The header variable is
the whole line: `Authorization: Basic ...`, `Authorization: Bearer ...`, or `Authorization:` for an
open server, which curl reads as "send no Authorization header". Only GET is ever sent.

Alertmanager answers the resource itself (a list or an object). Its errors are a JSON string, a
go-swagger {"code", "message"}, or plain text from the web config ("Unauthorized"). A failure raises
RwError with a D64 code: permission_denied (no credential, 401, 403), not_found (404), rate_limited
(429), invalid_input (400, 405, 413, 422, an answer over MAX_BYTES), timeout (curl 28), unreachable
(curl cannot connect, a 5xx), dependency (no curl) or internal. `details.status` carries the status.
"""

import json
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 60
MAX_BYTES = 50 * 1024 * 1024  # curl --max-filesize: no answer is read past this
MESSAGE_LIMIT = 512
_SLACK = 5.0
API = "/api/v2/"
NO_CREDENTIAL = (
    "ALERTMANAGER_URL or ALERTMANAGER_AUTH_HEADER is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _code(status):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "406", "413", "414", "422"):
        return "invalid_input"
    if status.startswith("5"):
        return "unreachable"
    return "internal"


def pairs(params):
    """Query parameters as (name, value) pairs: a dict (a list value repeats the name, as `filter`
    does) or a list of pairs. Empty values are dropped."""
    items = params.items() if isinstance(params, dict) else (params or [])
    out = []
    for name, value in items:
        values = value if isinstance(value, (list, tuple)) else [value]
        for v in values:
            if v is None or v == "":
                continue
            out.append((str(name), str(v).lower() if isinstance(v, bool) else str(v)))
    return out


def url_for(path, params=None):
    """The --expand-url template for /api/v2/<path>?<params>. Values are percent-encoded (`{` too),
    so an input can never become a curl variable reference."""
    query = urllib.parse.urlencode(pairs(params), quote_via=urllib.parse.quote, safe="")
    return "{{ALERTMANAGER_URL:trim}}" + API + path + (f"?{query}" if query else "")


def silence_segment(silence_id):
    """A silence id for /api/v2/silence/<id>; invalid_input unless it is a UUID."""
    silence_id = str(silence_id or "").strip()
    if not _UUID.match(silence_id):
        raise RwError("invalid_input", f"{silence_id!r} is not a silence id (a UUID)")
    return silence_id


def argv_for(path, params=None):
    return [
        "curl",
        "-sS",
        "--max-time",
        str(MAX_TIME),
        "--max-filesize",
        str(MAX_BYTES),
        "--variable",
        "%ALERTMANAGER_URL",
        "--variable",
        "%ALERTMANAGER_AUTH_HEADER",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "{{ALERTMANAGER_AUTH_HEADER:trim}}",
        "-w",
        "\n%{http_code}",
    ]


def _message(raw, doc):
    if isinstance(doc, str):
        return _clip(doc)
    if isinstance(doc, dict) and doc.get("message"):
        return _clip(doc["message"])
    return _clip(raw) if raw.strip() and doc is None else ""


def get(ctx, path, params=None):
    """GET /api/v2/<path>: the JSON answer; raises RwError for anything but a 2xx."""
    argv = argv_for(path, params)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Alertmanager did not answer within {MAX_TIME}s") from None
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
        if result.returncode == 63:
            raise RwError("invalid_input", f"Alertmanager's answer to /api/v2/{path} is larger than "
                                           f"{MAX_BYTES // (1024 * 1024)} MiB; narrow it with filter matchers")
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    try:
        doc = json.loads(raw) if raw.strip() else None
    except ValueError:
        doc = None
    if not status.startswith("2"):
        message = _message(raw, doc) or f"Alertmanager answered HTTP {status}"
        raise RwError(_code(status), f"HTTP {status}: {message}", details={"status": int(status or 0)})
    if doc is None:
        raise RwError("internal", f"Alertmanager answered HTTP {status} with a body that is not JSON")
    return doc
