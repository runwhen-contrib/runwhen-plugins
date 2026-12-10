"""One xMatters REST API v1 call through curl, so a recorded run replays it like any CLI call.

    doc = get(ctx, "events", {"status": ["ACTIVE", "SUSPENDED"], "limit": 100})
    doc = get(ctx, "events/8080f697-b0ee-4590-bab6-6fbe5b3c23ba", {"embed": ["properties"]})

The base URL (https://<company>.xmatters.com/api/xm/1) and the Authorization header value
(`Basic <base64>` or `Bearer <access token>`) reach curl through the environment the runner
materialized (`--variable %XMATTERS_BASE_URL --variable %XMATTERS_AUTH`, curl 8.3+, expanded by
`--expand-url` and `--expand-header`), so neither appears in a command line and a recorded argv
replays against any instance. `:trim` drops a trailing newline a value read from a file may carry.

A list-valued query parameter is sent the way xMatters documents it: each value percent-encoded
(a comma inside a group name becomes %2C) and the values joined with a literal comma.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found
(404), rate_limited (429), invalid_input (400, 405, 406, 409, 415, 422), unreachable (curl cannot
connect, a 5xx), timeout, dependency (no curl) or internal. `details.status` carries the HTTP
status and `details.subcode` xMatters' error subcode when it sent one.
"""

import json
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
PAGE_LIMIT = 1000  # the API's largest `limit`
NO_CREDENTIAL = (
    "XMATTERS_BASE_URL, XMATTERS_AUTH or XMATTERS_USERNAME is not set: the connection's credential "
    "did not reach this task; check the connection's secret placement"
)
# The connection's own user as a path segment, expanded by curl (`:url` percent-encodes it), so a
# recorded lookup replays without the variable set.
SELF = "{{XMATTERS_USERNAME:trim:url}}"


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(doc, status):
    """xMatters' error object: {"code", "reason", "message", "subcode"}."""
    if isinstance(doc, dict):
        message = str(doc.get("message") or doc.get("error_description") or doc.get("reason") or "").strip()
        if message:
            return _clip(message)
    return f"xMatters answered HTTP {status}"


def _code(status):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "406", "409", "415", "422"):
        return "invalid_input"
    return "internal"


def _value(value):
    if isinstance(value, (list, tuple)):
        return ",".join(urllib.parse.quote(str(v), safe="") for v in value if str(v) != "")
    if isinstance(value, bool):
        value = "true" if value else "false"
    return urllib.parse.quote(str(value), safe="")


def url_for(path, params=None):
    """The --expand-url template for <base>/<path>?<params>. Values are percent-encoded, so a `{{`
    in an input can never become a curl variable reference."""
    parts = []
    for key, value in (params or {}).items():
        if value is None or value == "" or value == [] or value == ():
            continue
        encoded = _value(value)
        if encoded:
            parts.append(f"{urllib.parse.quote(str(key), safe='')}={encoded}")
    return "{{XMATTERS_BASE_URL:trim}}/" + path + (("?" + "&".join(parts)) if parts else "")


def segment(value):
    """One path segment (an id, an event number or a name such as a group's), percent-encoded."""
    return urllib.parse.quote(str(value), safe="")


def argv(path, params=None):
    """The curl command line for one GET. Exposed so hand-written fixtures match exactly. A path
    that contains SELF also imports XMATTERS_USERNAME."""
    command = ["curl", "-sS", "--max-time", str(MAX_TIME), "--variable", "%XMATTERS_BASE_URL"]
    if SELF in path:
        command += ["--variable", "%XMATTERS_USERNAME"]
    return command + [
        "--variable",
        "%XMATTERS_AUTH",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{XMATTERS_AUTH:trim}}",
        "-w",
        "\n%{http_code}",
    ]


def get(ctx, path, params=None):
    """GET <base>/<path>; the JSON object. Raises RwError for anything but a 2xx."""
    command = argv(path, params)
    try:
        result = ctx.run(command, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"xMatters did not answer within {MAX_TIME}s") from None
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
        raise RwError("unreachable", f"xMatters answered HTTP {status}", details={"status": int(status)})
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        if status in ("401", "403", "404", "429"):
            raise RwError(_code(status), f"xMatters answered HTTP {status}", details={"status": int(status)}) from None
        raise RwError("internal", f"xMatters answered HTTP {status} with a body that is not JSON") from None
    if not status.startswith("2"):
        details = {"status": int(status) if status.isdigit() else 0}
        if isinstance(doc, dict) and doc.get("subcode"):
            details["subcode"] = str(doc["subcode"])
        raise RwError(_code(status), _message(doc, status), details=details)
    if not isinstance(doc, dict):
        raise RwError("internal", "xMatters' answer is not a JSON object")
    return doc


def status_of(exc):
    """The HTTP status an RwError from get() carries, or None."""
    return (getattr(exc, "details", None) or {}).get("status")


def pages(ctx, path, params, max_items, page_size=PAGE_LIMIT):
    """Every item of a paginated list ({count, total, data, links}), at most `max_items`.

    Pages with offset/limit. Returns (items, total, more): `more` is true when items are left
    that were not read (the answer said `total` is larger, or a `links.next` remained)."""
    page_size = max(1, min(PAGE_LIMIT, int(page_size), int(max_items)))
    items, total, offset = [], None, 0
    while True:
        doc = get(ctx, path, {**params, "offset": offset, "limit": page_size})
        batch = doc.get("data") or []
        if not isinstance(batch, list):
            raise RwError("internal", f"xMatters' {path} answer has no data list")
        items.extend(batch)
        if isinstance(doc.get("total"), int):
            total = doc["total"]
        offset += len(batch)
        has_next = bool((doc.get("links") or {}).get("next")) if isinstance(doc.get("links"), dict) else False
        done = not batch or (total is not None and offset >= total) or (total is None and not has_next)
        if done:
            return items, total if total is not None else len(items), False
        if len(items) >= max_items:
            return items[:max_items], total if total is not None else len(items), True
