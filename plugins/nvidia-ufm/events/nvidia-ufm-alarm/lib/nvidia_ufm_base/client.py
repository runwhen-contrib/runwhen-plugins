"""One UFM Enterprise REST call through curl, so a recorded run replays it like any CLI call.

    systems = get(ctx, "resources/systems", {"type": "switch"})
    port = get(ctx, "resources/ports/" + segment("72b68d41e11c7048_8"), {"cable_info": "true"})

The connection's credential reaches curl through the environment the runner materialized:
UFM_API_URL is the server plus the API prefix its auth method uses (`https://ufm.example.com/ufmRestV3`
for an access token, `.../ufmRest` for Basic) and UFM_AUTH is the whole Authorization header value
(`Basic <access token>` or `Basic <base64 of user:password>`). Both go in as curl templates
(`--variable %UFM_API_URL --variable %UFM_AUTH`, curl 8.3+, expanded by `--expand-url` and
`--expand-header`), so neither appears in a command line and a recorded argv replays against any
server and either auth method. `:trim` drops the trailing newline a value read from a file may carry.

UFM_VERIFY_TLS=false (the connection's verifyTls input) adds `--insecure`, for a UFM server that
still has the self-signed certificate it installs with; anything else verifies against the runtime's
CA store. It is the only value read from the environment in Python, and it is not secret.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found
(404), rate_limited (429), invalid_input (400, 405, 409, 413, 422), unreachable (curl cannot connect,
any 5xx), timeout, dependency (no curl) or internal. `details.status` carries the HTTP status.
"""

import json
import os
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
NO_CREDENTIAL = (
    "UFM_API_URL or UFM_AUTH is empty or not set: the connection's credential did not reach this "
    "task; check the connection's secret placement"
)
_TAGS = re.compile(r"<[^>]+>")


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def verify_tls():
    return (os.environ.get("UFM_VERIFY_TLS") or "").strip().lower() not in ("false", "0", "no")


def message(doc, raw, status):
    """UFM's own words for a failed call: {"error": "..."} (most routes), a JSON string, or the
    title of Apache's HTML error page (401)."""
    if isinstance(doc, dict):
        for key in ("error", "message", "detail", "description"):
            if isinstance(doc.get(key), str) and doc[key].strip():
                return _clip(doc[key])
    if isinstance(doc, str) and doc.strip():
        return _clip(doc)
    text = (raw or "").strip()
    if text.startswith("<"):
        title = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
        text = title.group(1) if title else _TAGS.sub(" ", text)
    text = _clip(text)
    return text or f"UFM answered HTTP {status}"


def code_for(status):
    if status in (401, 403):
        return "permission_denied"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limited"
    if status in (400, 405, 409, 413, 422):
        return "invalid_input"
    if 500 <= status <= 599:
        return "unreachable"
    return "internal"


def segment(value):
    """One path segment (a system GUID or name, a port name, an alarm id), percent-encoded."""
    return urllib.parse.quote(str(value), safe="")


def list_param(values):
    """UFM's list parameter form: [a,b] (percent-encoded with the rest of the query)."""
    return "[" + ",".join(str(v) for v in values) + "]"


def url_for(path, params=None):
    """The --expand-url template for <UFM_API_URL>/<path>?<params>. Every value is percent-encoded,
    so neither a `{{` (a curl template) nor a `[` (a curl glob) in an input reaches curl as such."""
    query = urllib.parse.urlencode(
        [(k, str(v)) for k, v in (params or {}).items() if v is not None and v != ""],
        quote_via=urllib.parse.quote,
        safe="",
    )
    return "{{UFM_API_URL:trim}}/" + path.lstrip("/") + (f"?{query}" if query else "")


def argv_for(path, params=None, insecure=None):
    """The curl command line for one GET. `insecure` None reads UFM_VERIFY_TLS."""
    insecure = (not verify_tls()) if insecure is None else insecure
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME)]
    if insecure:
        argv.append("--insecure")
    argv += [
        "--variable",
        "%UFM_API_URL",
        "--variable",
        "%UFM_AUTH",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{UFM_AUTH:trim}}",
        "-w",
        "\n%{http_code}",
    ]
    return argv


def call(ctx, path, params=None):
    """(JSON document, HTTP status, raw body) of one GET, whatever the status; raises RwError only
    when no HTTP answer came back (curl failed) or a 2xx body is not JSON."""
    argv = argv_for(path, params)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"UFM did not answer within {MAX_TIME}s") from None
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
    try:
        status = int(status.strip())
    except ValueError:
        raise RwError("internal", "curl printed no HTTP status") from None
    try:
        doc = json.loads(raw) if raw.strip() else None
    except ValueError:
        doc = None
        if 200 <= status <= 299:
            raise RwError("internal", f"UFM answered HTTP {status} with a body that is not JSON") from None
    return doc, status, raw


def get(ctx, path, params=None):
    """GET <prefix>/<path>; the JSON answer (a list or an object). Raises RwError for anything but a 2xx."""
    doc, status, raw = call(ctx, path, params)
    if not 200 <= status <= 299:
        text = message(doc, raw, status)
        if status == 401:
            text = f"UFM refused the credential (HTTP 401): {text}"
        raise RwError(code_for(status), text, details={"status": status})
    return doc


def one(doc):
    """A single object from an answer UFM sometimes wraps in a one-item list (get system by name,
    get ports by name)."""
    if isinstance(doc, list):
        doc = doc[0] if doc else None
    return doc if isinstance(doc, dict) else None


def items(doc):
    """The list of an answer: a plain JSON list, or the `data` list of a paged answer
    (`rpp`/`page_number`: {total_resources, filtered_resources, data})."""
    if isinstance(doc, list):
        return [x for x in doc if isinstance(x, dict)]
    if isinstance(doc, dict) and isinstance(doc.get("data"), list):
        return [x for x in doc["data"] if isinstance(x, dict)]
    raise RwError("internal", "UFM's answer is not a list")
