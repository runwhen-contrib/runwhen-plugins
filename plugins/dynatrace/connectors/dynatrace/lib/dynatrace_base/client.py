"""One Environment API v2 call to Dynatrace through curl, so a recorded run replays it like any CLI call.

    doc = get(ctx, "problems", {"problemSelector": 'status("open")'})
    doc = get(ctx, "entities/HOST-4C5D6E7F8091A2B3")

The environment URL and the access token reach curl through the environment the runner
materialized (`--variable %DT_ENVIRONMENT_URL --variable %DT_API_TOKEN`, curl 8.3+, expanded by
`--expand-url` and `--expand-header`), so neither appears in a command line and a recorded argv
replays against any environment. `:trim` drops the trailing newline a value read from a file or
Secret may carry. The token lookup sends the token in the body the same way (`--expand-data` with
`:json`).

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found
(404), rate_limited (429), invalid_input (400, 405, 413, 422), unreachable (curl cannot connect, a
5xx), timeout, dependency (no curl) or internal. `details.status` carries the HTTP status.
"""

import json
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
API = "/api/v2/"
NO_CREDENTIAL = (
    "DT_ENVIRONMENT_URL or DT_API_TOKEN is empty or not set: the connection's credential did not "
    "reach this task; check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(doc, status):
    """Dynatrace's ErrorEnvelope: {"error": {"code", "message", "constraintViolations": [...]}}."""
    error = doc.get("error") if isinstance(doc, dict) else None
    if isinstance(error, dict):
        parts = [str(error.get("message") or "").strip()]
        for violation in error.get("constraintViolations") or []:
            if isinstance(violation, dict) and violation.get("message"):
                where = violation.get("path") or violation.get("parameterLocation") or ""
                parts.append(f"{where}: {violation['message']}" if where else violation["message"])
        text = "; ".join(p for p in parts if p)
        if text:
            return _clip(text)
    return f"Dynatrace answered HTTP {status}"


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


def url_for(path, params=None):
    """The --expand-url template for /api/v2/<path>?<params>. Values are percent-encoded, so a
    `{{` in an input can never become a curl variable reference."""
    query = urllib.parse.urlencode(
        [(k, str(v)) for k, v in (params or {}).items() if v is not None and v != ""],
        quote_via=urllib.parse.quote,
        safe="",
    )
    return "{{DT_ENVIRONMENT_URL:trim}}" + API + path + (f"?{query}" if query else "")


def segment(value):
    """One path segment (an entity, problem or event id, a metric key), percent-encoded."""
    return urllib.parse.quote(str(value), safe=":")


def _argv(method, path, params, lookup):
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME)]
    if method != "GET":
        argv += ["-X", method]
    argv += [
        "--variable",
        "%DT_ENVIRONMENT_URL",
        "--variable",
        "%DT_API_TOKEN",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: Api-Token {{DT_API_TOKEN:trim}}",
    ]
    if lookup:
        argv += [
            "-H",
            "Content-Type: application/json",
            "--expand-data",
            '{"token":"{{DT_API_TOKEN:trim:json}}"}',
        ]
    argv += ["-w", "\n%{http_code}"]
    return argv


def call(ctx, method, path, params=None, lookup=False):
    """(JSON document, HTTP status) of one request; raises RwError for anything but a 2xx."""
    argv = _argv(method, path, params, lookup)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Dynatrace did not answer within {MAX_TIME}s") from None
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
        raise RwError("unreachable", f"Dynatrace answered HTTP {status}", details={"status": int(status)})
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        if status in ("401", "403", "404", "429"):
            raise RwError(_code(status), f"Dynatrace answered HTTP {status}", details={"status": int(status)}) from None
        raise RwError(
            "internal", f"Dynatrace answered HTTP {status} with a body that is not JSON"
        ) from None
    if not status.startswith("2"):
        raise RwError(_code(status), _message(doc, status), details={"status": int(status or 0)})
    if not isinstance(doc, dict):
        raise RwError("internal", "Dynatrace's answer is not a JSON object")
    return doc, status


def get(ctx, path, params=None):
    """GET /api/v2/<path>; the JSON object."""
    doc, _ = call(ctx, "GET", path, params)
    return doc


def lookup_token(ctx):
    """POST /api/v2/apiTokens/lookup with the connection's own token; its metadata."""
    doc, _ = call(ctx, "POST", "apiTokens/lookup", lookup=True)
    return doc


def pages(ctx, path, params, key, max_pages, keep_params=()):
    """Every item of a paged list (`key` names the array), at most `max_pages` pages.

    Dynatrace's rule for later pages: send nextPageKey and omit the other parameters, except the
    ones `keep_params` names (problems accept `fields` beside it). Returns (items, total, more):
    `more` is true when the last page read still had a nextPageKey."""
    items, total, page_params = [], None, dict(params)
    for _ in range(max(1, int(max_pages))):
        doc = get(ctx, path, page_params)
        batch = doc.get(key) or []
        if not isinstance(batch, list):
            raise RwError("internal", f"Dynatrace's {path} answer has no {key} list")
        items.extend(batch)
        if total is None and isinstance(doc.get("totalCount"), int):
            total = doc["totalCount"]
        next_key = doc.get("nextPageKey")
        if not next_key:
            return items, total if total is not None else len(items), False
        page_params = {"nextPageKey": next_key}
        page_params.update({k: params[k] for k in keep_params if params.get(k)})
    return items, total if total is not None else len(items), True
