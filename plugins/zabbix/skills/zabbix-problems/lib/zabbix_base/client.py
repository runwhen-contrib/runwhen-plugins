"""One Zabbix API (JSON-RPC 2.0) call through curl, so a recorded run replays it like any CLI call.

    hosts = call(ctx, "host.get", {"output": ["hostid", "host"]})
    version = call(ctx, "apiinfo.version", [], auth=False)

The API endpoint and the auth value reach curl through the environment the runner materialized
(`--variable %ZABBIX_URL --variable %ZABBIX_AUTH`, curl 8.3+, expanded by `--expand-url` and
`--expand-header`), so neither appears in a command line and a recorded argv replays against any
server. ZABBIX_URL is the whole endpoint (https://zabbix.example.com/api_jsonrpc.php); ZABBIX_AUTH
is an API token or a user.login session id, sent as `Authorization: Bearer <value>` (Zabbix 6.4+).
The request body is plain JSON in argv (`--data-binary`): it carries method parameters only, never
a secret. user.checkAuthentication is the exception: it takes the secret in the body, so its body
is an `--expand-data` template.

Zabbix answers errors with HTTP 200 and a JSON-RPC `error` member ({code, message, data}). A
failure raises RwError with a D64 code: permission_denied (no credential; "Not authorized.";
"Session terminated, re-login, please."; "API token expired."; 'No permissions to call "x.y".';
HTTP 401/403 from a proxy), not_found ("No permissions to referred object or it does not exist!";
HTTP 404: no API at that path), invalid_input (other -32602 and -32601), rate_limited (429),
unreachable (curl cannot connect, a 5xx), timeout, dependency (no curl) or internal. `details`
carries the HTTP status, and for JSON-RPC errors the rpc code and data.
"""

import json
import subprocess

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
CONTENT_TYPE = "application/json-rpc"
NO_CREDENTIAL = (
    "ZABBIX_URL or ZABBIX_AUTH is empty or not set: the connection's credential did not reach this "
    "task; check the connection's secret placement"
)
CHECK_AUTH_BODY = (
    '{"id":1,"jsonrpc":"2.0","method":"user.checkAuthentication",'
    '"params":{"{{ZABBIX_AUTH_TYPE:trim:json}}":"{{ZABBIX_AUTH:trim:json}}"}}'
)
# Error texts Zabbix uses for a credential it does not accept (CLocalApiClient, CUser).
AUTH_FAILURES = (
    "not authorized",
    "session terminated",
    "api token expired",
    "incorrect user name or password",
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def body(method, params):
    """The JSON-RPC request, compact with sorted keys so a recorded argv replays exactly."""
    return json.dumps(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    )


def argv(method, params, auth=True):
    out = ["curl", "-sS", "--max-time", str(MAX_TIME), "-X", "POST", "--variable", "%ZABBIX_URL"]
    if auth:
        out += ["--variable", "%ZABBIX_AUTH"]
    out += [
        "--expand-url",
        "{{ZABBIX_URL:trim}}",
        "-H",
        f"Content-Type: {CONTENT_TYPE}",
        "-H",
        "Accept: application/json",
    ]
    if auth:
        out += ["--expand-header", "Authorization: Bearer {{ZABBIX_AUTH:trim}}"]
    out += ["--data-binary", body(method, params), "-w", "\n%{http_code}"]
    return out


def check_auth_argv():
    """user.checkAuthentication with the connection's own token or session id in the body; it must
    be called without an Authorization header. ZABBIX_AUTH_TYPE (token | sessionid) names the
    parameter."""
    return [
        "curl", "-sS", "--max-time", str(MAX_TIME), "-X", "POST",
        "--variable", "%ZABBIX_URL",
        "--variable", "%ZABBIX_AUTH",
        "--variable", "%ZABBIX_AUTH_TYPE",
        "--expand-url", "{{ZABBIX_URL:trim}}",
        "-H", f"Content-Type: {CONTENT_TYPE}",
        "-H", "Accept: application/json",
        "--expand-data", CHECK_AUTH_BODY,
        "-w", "\n%{http_code}",
    ]


def rpc_code(code, data):
    """The D64 code for a JSON-RPC error {code, data}."""
    lowered = str(data or "").lower()
    if any(text in lowered for text in AUTH_FAILURES):
        return "permission_denied"
    if "no permissions to call" in lowered:
        return "permission_denied"
    if "no permissions to referred object" in lowered:
        return "not_found"
    if code in (-32602, -32601):
        return "invalid_input"
    return "internal"


def is_method_denied(exc):
    """True when the error is the role refusing the method ('No permissions to call "x.y".'),
    which Zabbix checks after it has accepted the credential."""
    data = str((getattr(exc, "details", None) or {}).get("rpcData") or "")
    return "no permissions to call" in data.lower()


def is_auth_failure(exc):
    data = str((getattr(exc, "details", None) or {}).get("rpcData") or "").lower()
    return any(text in data for text in AUTH_FAILURES)


def _http_code(status):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    return "internal"


def _http_message(status):
    if status == "404":
        return (
            "the server answered HTTP 404: there is no Zabbix API at this path; check the "
            "connection's apiPath (/api_jsonrpc.php, or /zabbix/api_jsonrpc.php on package installs)"
        )
    if status == "412":
        return "the server answered HTTP 412: it did not accept the request's Content-Type"
    return f"the server answered HTTP {status}"


def run(ctx, command, method):
    """The `result` of one JSON-RPC call made by `command` (an argv); raises RwError otherwise."""
    try:
        result = ctx.run(command, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Zabbix did not answer {method} within {MAX_TIME}s") from None
    except FileNotFoundError:
        raise RwError("dependency", "curl is not installed in this runtime") from None
    if result.returncode != 0:
        stderr = _clip(result.stderr or "") or f"curl exited {result.returncode}"
        # curl exits 2 when --variable names an unset variable ("variable expansion failure") or
        # one that expands to nothing ("blank argument"): the argv is otherwise always valid.
        if result.returncode == 2:
            raise RwError("permission_denied", NO_CREDENTIAL)
        if result.returncode == 127:
            raise RwError("dependency", stderr)
        if result.returncode == 28:
            raise RwError("timeout", stderr)
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    if status.startswith("5"):
        raise RwError("unreachable", f"Zabbix answered {method} with HTTP {status}", details={"status": int(status)})
    if not status.startswith("2"):
        details = {"status": int(status)} if status.isdigit() else {}
        raise RwError(_http_code(status), f"Zabbix {method}: {_http_message(status)}", details=details)
    try:
        doc = json.loads(raw) if raw.strip() else None
    except ValueError:
        raise RwError(
            "internal",
            f"Zabbix answered {method} with a body that is not JSON: is the URL a Zabbix frontend "
            "and apiPath its api_jsonrpc.php?",
        ) from None
    if isinstance(doc, list) and len(doc) == 1:
        doc = doc[0]
    if not isinstance(doc, dict) or ("result" not in doc and "error" not in doc):
        raise RwError("internal", f"Zabbix's answer to {method} is not a JSON-RPC response")
    error = doc.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        code = code if isinstance(code, int) else 0
        message = str(error.get("message") or "").strip()
        data = str(error.get("data") or "").strip()
        text = " ".join(p for p in (message, data) if p) or "an error with no message"
        raise RwError(
            rpc_code(code, data),
            _clip(f"Zabbix {method}: {text}"),
            details={"status": 200, "rpcCode": code, "rpcData": _clip(data)},
        )
    return doc.get("result")


def call(ctx, method, params=None, auth=True):
    """The `result` of `method` with `params` (an object; [] for apiinfo.version)."""
    return run(ctx, argv(method, {} if params is None else params, auth=auth), method)


def rows(ctx, method, params):
    """A *.get method's result, which must be a list of objects."""
    result = call(ctx, method, params)
    if not isinstance(result, list):
        raise RwError("internal", f"Zabbix's answer to {method} is not a list")
    return [r for r in result if isinstance(r, dict)]


def check_authentication(ctx):
    """The user behind the connection's token or session (user.checkAuthentication)."""
    result = run(ctx, check_auth_argv(), "user.checkAuthentication")
    if not isinstance(result, dict) or not result.get("userid"):
        raise RwError("internal", "Zabbix's answer to user.checkAuthentication has no userid")
    return result
