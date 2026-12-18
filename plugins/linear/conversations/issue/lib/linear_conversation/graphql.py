"""One call to Linear's GraphQL API through curl, so a recorded run replays it like any CLI call.

    data = query(ctx, "query { viewer { id name organization { id } } }")

The API key never appears in argv: curl imports LINEAR_API_KEY from the environment the runner
materialized (`--variable %LINEAR_API_KEY`, curl 8.3+) and expands it into the Authorization
header (`--expand-header`). A personal API key is sent without a `Bearer` prefix; `:trim` drops
the trailing newline a key read from a file or Secret often has, which would otherwise end up
inside the header.

The request goes to LINEAR_API_URL, the GraphQL endpoint the connection's auth script wrote (the
apiUrl input, by default Linear's own), imported the same way (`--expand-url`). When it is not set
curl falls back to DEFAULT_URL. argv holds only the template, so a recorded run replays whatever
endpoint it was recorded against.

A failure raises RwError with a D64 code: permission_denied (no or an empty LINEAR_API_KEY, 401,
403, an authentication or forbidden GraphQL error), rate_limited (429, a ratelimited GraphQL error), not_found (an entity
that does not exist), unreachable (curl cannot connect, a 5xx), timeout, dependency (no curl) or
internal.
"""

import json
import os
import subprocess

from .errors import RwError

DEFAULT_URL = "https://api.linear.app/graphql"
URL_ENV = "LINEAR_API_URL"
MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
KEY_ENV = "LINEAR_API_KEY"
NO_KEY = (
    f"{KEY_ENV} is empty or not set: the connection's API key did not reach this task; "
    "check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _graphql_code(errors):
    """(code, message) for the first GraphQL error of a response."""
    first = errors[0] if errors and isinstance(errors[0], dict) else {}
    ext = first.get("extensions") if isinstance(first.get("extensions"), dict) else {}
    kind = f"{ext.get('type', '')} {ext.get('code', '')}".lower()
    message = _clip(first.get("message") or "Linear returned an error")
    if "authentication" in kind or "unauthenticated" in kind:
        return "permission_denied", message
    if "forbidden" in kind or "permission" in kind:
        return "permission_denied", message
    if "ratelimit" in kind.replace("_", "").replace(" ", ""):
        return "rate_limited", message
    if "not found" in kind or "not_found" in kind or "entity not found" in message.lower():
        return "not_found", message
    return "internal", message


def query(ctx, text, variables=None):
    """Run one GraphQL query and return its `data` object."""
    if KEY_ENV in os.environ and not os.environ[KEY_ENV].strip():
        raise RwError("permission_denied", NO_KEY)
    body = {"query": text}
    if variables:
        body["variables"] = variables
    argv = [
        "curl",
        "-sS",
        "--max-time",
        str(MAX_TIME),
        "-X",
        "POST",
        "--variable",
        f"%{URL_ENV}={DEFAULT_URL}",
        "--expand-url",
        "{{" + URL_ENV + ":trim}}",
        "-H",
        "Content-Type: application/json",
        "--variable",
        "%LINEAR_API_KEY",
        "--expand-header",
        "Authorization: {{LINEAR_API_KEY:trim}}",
        "--data",
        json.dumps(body, separators=(",", ":"), sort_keys=True),
        "-w",
        "\n%{http_code}",
    ]
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Linear did not answer within {MAX_TIME}s") from None
    except FileNotFoundError:
        raise RwError("dependency", "curl is not installed in this runtime") from None
    if result.returncode != 0:
        stderr = _clip(result.stderr or "") or f"curl exited {result.returncode}"
        # curl exits 2 ("variable expansion failure") when --variable names an unset variable.
        if result.returncode == 2 and "variable" in (result.stderr or "").lower():
            raise RwError("permission_denied", NO_KEY)
        if result.returncode == 127:
            raise RwError("dependency", stderr)
        if result.returncode == 28:
            raise RwError("timeout", stderr)
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    if status == "429":
        raise RwError("rate_limited", "Linear rate-limited the request (HTTP 429)")
    if status.startswith("5"):
        raise RwError("unreachable", f"Linear answered HTTP {status}")
    try:
        doc = json.loads(raw)
    except ValueError:
        if status in ("401", "403"):
            raise RwError("permission_denied", f"Linear answered HTTP {status}") from None
        raise RwError(
            "internal", f"Linear answered HTTP {status} with a body that is not JSON"
        ) from None
    if not isinstance(doc, dict):
        raise RwError("internal", "Linear's answer is not a JSON object")
    if doc.get("errors"):
        code, message = _graphql_code(doc["errors"])
        if status in ("401", "403") and code == "internal":
            code = "permission_denied"
        raise RwError(code, message)
    if status in ("401", "403"):
        raise RwError("permission_denied", f"Linear answered HTTP {status}")
    data = doc.get("data")
    if not isinstance(data, dict):
        raise RwError("internal", "Linear's answer has no data")
    return data
