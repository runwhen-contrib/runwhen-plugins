"""One Harness NextGen API call through curl, so a recorded run replays it like any CLI call.

    doc = call(ctx, "POST", "pipeline/api/pipelines/execution/summary",
               {"projectIdentifier": "payments", "size": 20}, body={"filterType": "PipelineExecution"})
    doc = call(ctx, "GET", "ng/api/projects", {"pageSize": 100}, org=True)

Every call carries `accountIdentifier` (and, with `org=True`, `orgIdentifier`) from the connection's
credential: the URL is a curl template (`{{HARNESS_ACCOUNT_ID:trim:url}}`), so neither the account nor
the endpoint nor the API key (`x-api-key: {{HARNESS_PLATFORM_API_KEY:trim}}`) appears in a command
line, and a recorded argv replays against any account. Other query values are percent-encoded, so a
`{{` in an input never becomes a curl variable reference. A body is sent with `--data-binary` as
literal JSON, or with `--expand-data` when it must name the account or org (the ACL check), whose
placeholders `@@ACCOUNT@@` and `@@ORG@@` become `{{HARNESS_ACCOUNT_ID:trim:json}}` and
`{{HARNESS_ORG_ID:trim:json}}`.

Harness answers {"status": "SUCCESS", "data": ...} or {"status": "ERROR"|"FAILURE", "code", "message",
"responseMessages": [...]}. A failure raises RwError with a D64 code: permission_denied (no credential,
401, 403), not_found (404, and the 400 Harness sends for an execution or entity that "does not exist"),
rate_limited (429), invalid_input (other 400, 405, 413, 422), unreachable (curl cannot connect, a 5xx),
timeout, dependency (no curl) or internal. `details` carries the HTTP status and Harness' code.
"""

import json
import re
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
ACCOUNT = "@@ACCOUNT@@"
ORG = "@@ORG@@"
NO_CREDENTIAL = (
    "HARNESS_ENDPOINT, HARNESS_ACCOUNT_ID, HARNESS_ORG_ID or HARNESS_PLATFORM_API_KEY is empty or not "
    "set: the connection's credential did not reach this task; check the connection's secret placement"
)
_MISSING = re.compile(r"does not exist|doesn't exist|not found|has been deleted", re.IGNORECASE)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def _message(doc, status):
    """Harness' failure envelope: message, else the first responseMessages entry."""
    if isinstance(doc, dict):
        text = str(doc.get("message") or "").strip()
        if not text:
            for item in doc.get("responseMessages") or []:
                if isinstance(item, dict) and item.get("message"):
                    text = str(item["message"]).strip()
                    break
        if text:
            return _clip(text)
    return f"Harness answered HTTP {status}"


def _code(status, message):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "400" and _MISSING.search(message or ""):
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "409", "413", "422"):
        return "invalid_input"
    return "internal"


def query(params=None, org=True):
    """The query string template: accountIdentifier (and orgIdentifier) from the credential, then
    `params` percent-encoded. A list value repeats the parameter (status=Failed&status=Errored)."""
    parts = ["accountIdentifier={{HARNESS_ACCOUNT_ID:trim:url}}"]
    if org:
        parts.append("orgIdentifier={{HARNESS_ORG_ID:trim:url}}")
    pairs = []
    for key, value in (params or {}).items():
        values = value if isinstance(value, (list, tuple)) else [value]
        for item in values:
            if item is None or item == "":
                continue
            if isinstance(item, bool):
                item = "true" if item else "false"
            pairs.append((key, str(item)))
    if pairs:
        parts.append(urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote, safe=""))
    return "&".join(parts)


def url_for(path, params=None, org=True):
    """The --expand-url template for /<path>?<query>."""
    return "{{HARNESS_ENDPOINT:trim}}/" + path.lstrip("/") + "?" + query(params, org)


def segment(value):
    """One path segment (an execution, pipeline or project identifier), percent-encoded."""
    return urllib.parse.quote(str(value), safe="")


def expand_body(body):
    """A JSON body for --expand-data: account and org placeholders become curl templates. Every
    other `{{` is escaped as curl wants (`{{{{`), so no value can name a variable."""
    text = json.dumps(body, separators=(",", ":"), sort_keys=False)
    text = text.replace("{{", "\\u007b\\u007b")
    return text.replace(f'"{ACCOUNT}"', '"{{HARNESS_ACCOUNT_ID:trim:json}}"').replace(
        f'"{ORG}"', '"{{HARNESS_ORG_ID:trim:json}}"'
    )


def argv_for(method, path, params=None, body=None, org=True, expand=False):
    argv = ["curl", "-sS", "--max-time", str(MAX_TIME)]
    if method != "GET":
        argv += ["-X", method]
    argv += [
        "--variable",
        "%HARNESS_ENDPOINT",
        "--variable",
        "%HARNESS_ACCOUNT_ID",
    ]
    if org or expand:
        argv += ["--variable", "%HARNESS_ORG_ID"]
    argv += [
        "--variable",
        "%HARNESS_PLATFORM_API_KEY",
        "--expand-url",
        url_for(path, params, org),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "x-api-key: {{HARNESS_PLATFORM_API_KEY:trim}}",
    ]
    if body is not None:
        argv += ["-H", "Content-Type: application/json"]
        if expand:
            argv += ["--expand-data", expand_body(body)]
        else:
            argv += ["--data-binary", json.dumps(body, separators=(",", ":"))]
    argv += ["-w", "\n%{http_code}"]
    return argv


def call(ctx, method, path, params=None, body=None, org=True, expand=False):
    """The `data` of one request; raises RwError for anything but a 2xx SUCCESS."""
    argv = argv_for(method, path, params, body, org, expand)
    try:
        result = ctx.run(argv, timeout=MAX_TIME + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Harness did not answer within {MAX_TIME}s") from None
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
    if status.startswith("5"):
        message = _message(doc, status) if isinstance(doc, dict) else f"Harness answered HTTP {status}"
        raise RwError("unreachable", message, details={"status": int(status)})
    if doc is None:
        if status in ("401", "403", "404", "429"):
            raise RwError(_code(status, ""), f"Harness answered HTTP {status}", details={"status": int(status)})
        raise RwError("internal", f"Harness answered HTTP {status} with a body that is not JSON")
    if not status.startswith("2") or (isinstance(doc, dict) and doc.get("status") in ("ERROR", "FAILURE")):
        message = _message(doc, status)
        code = doc.get("code") if isinstance(doc, dict) else None
        details = {"status": int(status or 0)}
        if code:
            details["code"] = str(code)
        raise RwError(_code(status, message), message, details=details)
    if not isinstance(doc, dict):
        raise RwError("internal", "Harness' answer is not a JSON object")
    return doc.get("data") if "data" in doc else doc


def status_of(exc):
    """The HTTP status an RwError from `call` carries, or None."""
    return (getattr(exc, "details", None) or {}).get("status")
