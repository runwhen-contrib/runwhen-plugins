"""One BigPanda REST call (base /resources/v2.0) through curl, so a recorded run replays it like any CLI call.

    envs = get(ctx, "environments")
    page = get(ctx, f"environments/{environment_segment('')}/incidents", {"expand": "alerts"})

The API URL (scheme + host), the User API key and the connection's environment id reach curl through the
environment the runner materialized (`--variable %BIGPANDA_API_URL --variable %BIGPANDA_API_KEY`, and
`%BIGPANDA_ENVIRONMENT_ID` when the path names the connection's environment; curl 8.3+, expanded by
`--expand-url` and `--expand-header`). Neither the key nor the URL appears in a command line, so a
recorded argv replays against any organization. `:trim` drops the trailing newline a value read from a
file or Secret may carry; `:url` percent-encodes the environment id.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found (404),
rate_limited (429), invalid_input (400, 405, 413, 422), unreachable (curl cannot connect, a 5xx),
timeout, dependency (no curl) or internal. `details.status` carries the HTTP status.
"""

import json
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
API = "/resources/v2.0/"
CONNECTION_ENVIRONMENT = "{{BIGPANDA_ENVIRONMENT_ID:trim:url}}"
_SEGMENT = re.compile(r"^[^/\s?#{}]{1,128}$")
NO_CREDENTIAL = (
    "BIGPANDA_API_URL, BIGPANDA_API_KEY or BIGPANDA_ENVIRONMENT_ID is empty or not set: the connection's "
    "credential did not reach this task; check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(doc, status):
    """BigPanda's error-response-v1 is {"status", "errors": [..]}; some endpoints answer {"status", "message"}."""
    if isinstance(doc, dict):
        errors = doc.get("errors")
        if isinstance(errors, list) and errors:
            text = "; ".join(str(e.get("message", e) if isinstance(e, dict) else e) for e in errors)
            if text.strip():
                return _clip(text)
        for key in ("message", "error", "detail"):
            if isinstance(doc.get(key), str) and doc[key].strip():
                return _clip(doc[key])
    return f"BigPanda answered HTTP {status}"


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


def segment(value, name="id"):
    """One literal path segment (an environment or incident id), percent-encoded."""
    text = str(value or "").strip()
    if not _SEGMENT.match(text):
        raise RwError("invalid_input", f"{name} must be one path segment (no '/', spaces or braces), got {text!r}")
    return urllib.parse.quote(text, safe="")


def environment_segment(environment):
    """The environment's path segment: the connection's own (a curl template) when `environment` is empty."""
    if not str(environment or "").strip():
        return CONNECTION_ENVIRONMENT
    return segment(environment, "environment")


def url_for(path, params=None):
    """The --expand-url template for /resources/v2.0/<path>?<params>. Values are percent-encoded, so a
    `{{` in an input can never become a curl variable reference."""
    query = urllib.parse.urlencode(
        [(k, str(v)) for k, v in (params or {}).items() if v is not None and v != ""],
        quote_via=urllib.parse.quote,
        safe="",
    )
    return "{{BIGPANDA_API_URL:trim}}" + API + path + (f"?{query}" if query else "")


def argv_for(path, params=None):
    """The curl argv of one GET; fixtures and unit tests build theirs with it."""
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME), "--variable", "%BIGPANDA_API_URL", "--variable", "%BIGPANDA_API_KEY"]
    if CONNECTION_ENVIRONMENT in path:
        argv += ["--variable", "%BIGPANDA_ENVIRONMENT_ID"]
    argv += [
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: Bearer {{BIGPANDA_API_KEY:trim}}",
        "-w",
        "\n%{http_code}",
    ]
    return argv


def get(ctx, path, params=None):
    """The JSON value (object or list) of GET /resources/v2.0/<path>; raises RwError for anything but a 2xx."""
    argv = argv_for(path, params)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"BigPanda did not answer within {MAX_TIME}s") from None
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
        raise RwError("unreachable", f"BigPanda answered HTTP {status}", details={"status": int(status)})
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        if status and not status.startswith("2"):
            raise RwError(_code(status), f"BigPanda answered HTTP {status}", details={"status": int(status)}) from None
        raise RwError("internal", f"BigPanda answered HTTP {status} with a body that is not JSON") from None
    if not status.startswith("2"):
        raise RwError(_code(status), _message(doc, status), details={"status": int(status or 0)})
    return doc
