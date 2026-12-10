"""One App Control REST API v1 call through curl, so a recorded run replays it like any CLI call.

    rows = get(ctx, "computer", [("q", "connected:false"), ("limit", "100")])
    one = get(ctx, "computer/1201")

The server URL and the API token reach curl through the environment the runner materialized
(`--variable %CBAC_SERVER_URL --variable %CBAC_API_TOKEN`, curl 8.3+, expanded by `--expand-url`
and `--expand-header`), so neither appears in a command line and a recorded argv replays against
any server. `:trim` drops the trailing newline a value read from a file or Secret may carry. The
token goes in App Control's own header, `X-Auth-Token`.

CBAC_VERIFY_TLS=false (the connection's verifyTls input, cbapi's ssl_verify) adds `--insecure`
for a server with a self-signed certificate; anything else verifies against the runtime's CA store.

Query parameters are a list of (name, value) pairs because App Control repeats `q` (conditions
are ANDed). A failure raises RwError with a D64 code: permission_denied (no credential, 401 or 403:
App Control answers 401 both for a bad token and for a console user without the permission),
not_found (404), rate_limited (429), invalid_input (400, 405, 413, 422), unreachable (curl cannot
connect, any 5xx: a 503 is the server's own "Service Unavailable"), timeout, dependency (no curl)
or internal. `details.status` carries the HTTP status.
"""

import json
import os
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
API = "/api/bit9platform/v1/"
NO_CREDENTIAL = (
    "CBAC_SERVER_URL or CBAC_API_TOKEN is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(raw, doc, status):
    """App Control's error text: a JSON {"message"} when there is one, else the body's text."""
    if isinstance(doc, dict):
        for key in ("message", "error", "errorMessage"):
            if isinstance(doc.get(key), str) and doc[key].strip():
                return _clip(f"App Control answered HTTP {status}: {doc[key]}")
    text = _clip(raw or "")
    if text and not text.lstrip().startswith("<"):
        return _clip(f"App Control answered HTTP {status}: {text}")
    return f"App Control answered HTTP {status}"


def _code(status):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "413", "422"):
        return "invalid_input"
    return "internal"


def _pairs(params):
    if params is None:
        return []
    if isinstance(params, dict):
        params = list(params.items())
    out = []
    for key, value in params:
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        out.append((str(key), str(value)))
    return out


def url_for(path, params=None):
    """The --expand-url template for /api/bit9platform/v1/<path>?<params>. Values are
    percent-encoded, so a `{{` in an input can never become a curl variable reference."""
    query = urllib.parse.urlencode(_pairs(params), quote_via=urllib.parse.quote, safe="")
    return "{{CBAC_SERVER_URL:trim}}" + API + path + (f"?{query}" if query else "")


def segment(value):
    """One path segment (an object id), percent-encoded."""
    return urllib.parse.quote(str(value), safe="")


def verify_tls():
    return (os.environ.get("CBAC_VERIFY_TLS") or "").strip().lower() not in ("false", "0", "no")


def argv_for(path, params=None, insecure=None):
    """The curl command line for one GET. `insecure` None reads CBAC_VERIFY_TLS."""
    insecure = (not verify_tls()) if insecure is None else insecure
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME)]
    if insecure:
        argv.append("--insecure")
    argv += [
        "--variable",
        "%CBAC_SERVER_URL",
        "--variable",
        "%CBAC_API_TOKEN",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "X-Auth-Token: {{CBAC_API_TOKEN:trim}}",
        "-w",
        "\n%{http_code}",
    ]
    return argv


def get(ctx, path, params=None):
    """The JSON answer (a list for a collection, an object for one id) of GET /api/bit9platform/v1/<path>;
    raises RwError for anything but a 2xx."""
    argv = argv_for(path, params)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"App Control did not answer within {MAX_TIME}s") from None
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
        doc = json.loads(raw) if raw.strip() else None
    except ValueError:
        doc = None
        if status.startswith("2"):
            raise RwError("internal", f"App Control answered HTTP {status} with a body that is not JSON") from None
    if status.startswith("5"):
        raise RwError("unreachable", _message(raw, doc, status), details={"status": int(status)})
    if not status.startswith("2"):
        raise RwError(_code(status), _message(raw, doc, status), details={"status": int(status or 0)})
    if doc is None:
        raise RwError("internal", f"App Control answered HTTP {status} with an empty body")
    return doc


def status_of(exc):
    """The HTTP status an RwError from get() carries, or None."""
    return (getattr(exc, "details", None) or {}).get("status")


def count(ctx, obj, conditions=()):
    """How many objects match: GET <obj>?q=...&limit=-1 answers {"count": n}."""
    doc = get(ctx, obj, [("q", c) for c in conditions] + [("limit", "-1")])
    if isinstance(doc, dict) and isinstance(doc.get("count"), int):
        return doc["count"]
    if isinstance(doc, list):
        return len(doc)
    raise RwError("internal", f"App Control's count of {obj} is not {{\"count\": n}}")


def collect(ctx, obj, conditions=(), sort="id ASC", page_size=500, max_items=1000):
    """Up to `max_items` objects matching `conditions`, read in pages with limit/offset, in `sort`
    order. Returns (items, more): `more` is true when the last page was full at max_items, so
    there may be more than were read."""
    items, offset = [], 0
    page_size = max(1, min(int(page_size), int(max_items)))
    while len(items) < max_items:
        want = min(page_size, max_items - len(items))
        params = [("q", c) for c in conditions] + [("sort", sort), ("limit", str(want)), ("offset", str(offset))]
        batch = get(ctx, obj, params)
        if not isinstance(batch, list):
            raise RwError("internal", f"App Control's {obj} answer is not a list")
        batch = [b for b in batch if isinstance(b, dict)]
        items.extend(batch)
        if len(batch) < want:
            return items, False
        offset += len(batch)
    return items, True
