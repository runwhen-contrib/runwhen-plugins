"""One Prometheus HTTP API v1 read through curl, so a recorded run replays it like any CLI call.

    data, warnings = get(ctx, "query", [("query", "up"), ("time", "1797291066.599")])
    data, warnings = get(ctx, "label/__name__/values", [("match[]", '{job="node-exporter"}')])

The server URL (scheme, host and any path prefix) and the Authorization header line reach curl
through the environment the runner materialized (`--variable %PROMETHEUS_URL --variable
%PROMETHEUS_AUTH_HEADER`, curl 8.3+, expanded by `--expand-url` and `--expand-header`), so neither
appears in a command line and a recorded argv replays against any server. The header variable is
the whole line: `Authorization: Basic ...`, `Authorization: Bearer ...`, or `Authorization:` for an
open server, which curl reads as "send no Authorization header". `:trim` drops the trailing newline
a value read from a file or Secret may carry. Only GET is ever sent.

Prometheus answers {"status": "success", "data", "warnings"} or {"status": "error", "errorType",
"error"}. A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403),
not_found (404), rate_limited (429), invalid_input (400 bad_data, 422 execution, 405, 413, an answer
over MAX_BYTES), timeout (curl 28, errorType timeout), unreachable (curl cannot connect, a 5xx),
dependency (no curl) or internal. `details.status` carries the HTTP status.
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
API = "/api/v1/"
NO_CREDENTIAL = (
    "PROMETHEUS_URL or PROMETHEUS_AUTH_HEADER is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)
_LABEL = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _code(status, error_type=""):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "406", "413", "414", "422"):
        return "invalid_input"
    if error_type == "timeout":
        return "timeout"
    return "internal"


def pairs(params):
    """Query parameters as (name, value) pairs: a dict (a list value repeats the name, as match[]
    does) or a list of pairs. Empty values are dropped."""
    items = params.items() if isinstance(params, dict) else (params or [])
    out = []
    for name, value in items:
        values = value if isinstance(value, (list, tuple)) else [value]
        for v in values:
            if v is None or v == "":
                continue
            out.append((str(name), str(v)))
    return out


def url_for(path, params=None):
    """The --expand-url template for /api/v1/<path>?<params>. Values are percent-encoded (`{` too),
    so an input can never become a curl variable reference."""
    query = urllib.parse.urlencode(pairs(params), quote_via=urllib.parse.quote, safe="")
    return "{{PROMETHEUS_URL:trim}}" + API + path + (f"?{query}" if query else "")


def label_segment(name):
    """A label name for /api/v1/label/<name>/values; invalid_input unless it is a Prometheus label name."""
    name = str(name or "").strip()
    if not _LABEL.match(name):
        raise RwError("invalid_input", f"{name!r} is not a Prometheus label name ([a-zA-Z_][a-zA-Z0-9_]*)")
    return name


def argv_for(path, params=None):
    return [
        "curl",
        "-sS",
        "--max-time",
        str(MAX_TIME),
        "--max-filesize",
        str(MAX_BYTES),
        "--variable",
        "%PROMETHEUS_URL",
        "--variable",
        "%PROMETHEUS_AUTH_HEADER",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "{{PROMETHEUS_AUTH_HEADER:trim}}",
        "-w",
        "\n%{http_code}",
    ]


def _envelope_error(doc):
    if isinstance(doc, dict) and doc.get("status") == "error":
        return str(doc.get("errorType") or ""), _clip(doc.get("error") or "")
    return "", ""


def call(ctx, path, params=None):
    """(data, warnings, HTTP status) of one GET; raises RwError for anything but a 2xx success."""
    argv = argv_for(path, params)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Prometheus did not answer within {MAX_TIME}s") from None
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
            raise RwError(
                "invalid_input",
                f"Prometheus's answer to /api/v1/{path} is larger than {MAX_BYTES // (1024 * 1024)} MiB; narrow the "
                "query (a selector, a shorter range, a larger step)",
            )
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        doc = None
    error_type, message = _envelope_error(doc)
    if not status.startswith("2"):
        if not message:
            message = _clip(raw) if raw.strip() and doc is None else ""
        message = message or f"Prometheus answered HTTP {status}"
        code = _code(status, error_type)
        if code == "internal" and status.startswith("5"):
            code = "unreachable" if error_type != "timeout" else "timeout"
        raise RwError(code, f"HTTP {status}: {message}", details={"status": int(status or 0), "errorType": error_type})
    if doc is None:
        raise RwError("internal", f"Prometheus answered HTTP {status} with a body that is not JSON")
    if not isinstance(doc, dict) or doc.get("status") != "success":
        raise RwError(_code(status, error_type), message or "Prometheus's answer is not a success envelope")
    warnings = [_clip(w) for w in doc.get("warnings") or [] if isinstance(w, str)]
    warnings += [_clip(w) for w in doc.get("infos") or [] if isinstance(w, str)]
    return doc.get("data"), warnings, status


def get(ctx, path, params=None):
    """GET /api/v1/<path>: (data, warnings)."""
    data, warnings, _ = call(ctx, path, params)
    return data, warnings
