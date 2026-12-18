"""One call to Splunk's management (REST) API through curl, so a recorded run replays it like any CLI call.

    doc = rest_get(ctx, "services/data/indexes", {"count": 0})
    doc = oneshot(ctx, "search index=main error | head 5", "-15m", "now", 100)

The management URL and the Authorization header value reach curl through the environment the runner
materialized (`--variable %SPLUNK_URL --variable %SPLUNK_AUTHORIZATION`, curl 8.3+, expanded by `--expand-url`
and `--expand-header`), so neither appears in a command line and a recorded argv replays against any
deployment. SPLUNK_AUTHORIZATION is `Bearer <token>` or `Basic <base64>`, as the auth method wrote it. Search
parameters go in a form body with `--data-urlencode` (which expands no `{{...}}` template). Every request asks
for `output_mode=json`.

SPLUNK_VERIFY_TLS=false (the connection's verifyTls input) adds `--insecure`: Splunk's management port ships with
a self-signed certificate. Replay has no credential environment and so builds the verifying argv; fixtures are
recorded with verification on.

A failure raises RwError with a D64 code: permission_denied (no credential, 401, 403), not_found (404),
invalid_input (400, a bad search), rate_limited (429, or 503 for a search quota), unreachable (curl cannot
connect, other 5xx), timeout, dependency (no curl) or internal. `details.status` carries the HTTP status.
"""

import json
import os
import subprocess
import urllib.parse

from .errors import RwError

MAX_TIME = 30
MESSAGE_LIMIT = 512
_SLACK = 5.0
NO_CREDENTIAL = (
    "SPLUNK_URL or SPLUNK_AUTHORIZATION is empty or not set: the connection's credential did not reach "
    "this task; check the connection's secret placement"
)


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_LIMIT else text[: MESSAGE_LIMIT - 3] + "..."


def messages_of(doc):
    """Splunk's [{type, text}] messages from an answer, in either of its shapes."""
    out = []
    for msg in (doc.get("messages") if isinstance(doc, dict) else None) or []:
        if isinstance(msg, dict) and msg.get("text"):
            out.append({"type": str(msg.get("type") or "INFO"), "text": _clip(msg["text"])})
    return out


def _message(doc, status):
    texts = [m["text"] for m in messages_of(doc) if m["type"] in ("ERROR", "FATAL", "WARN")]
    texts = texts or [m["text"] for m in messages_of(doc)]
    return _clip("; ".join(texts)) if texts else f"Splunk answered HTTP {status}"


def _code(status, text=""):
    if status in ("401", "403"):
        return "permission_denied"
    if status == "404":
        return "not_found"
    if status == "429":
        return "rate_limited"
    if status in ("400", "405", "409", "413", "422"):
        return "invalid_input"
    return "internal"


def verify_tls():
    return (os.environ.get("SPLUNK_VERIFY_TLS") or "").strip().lower() not in ("false", "0", "no")


def url_for(path, params=None):
    """The --expand-url template for <path>?<params>&output_mode=json. Values are percent-encoded, so a `{{` in an
    input can never become a curl variable reference."""
    pairs = [(k, str(v)) for k, v in (params or {}).items() if v is not None and v != ""]
    pairs.append(("output_mode", "json"))
    query = urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote, safe="")
    return "{{SPLUNK_URL:trim}}/" + path.lstrip("/") + "?" + query


def segment(value):
    """One path segment (a saved search's name, a sid), percent-encoded."""
    return urllib.parse.quote(str(value), safe="")


def argv_for(method, path, params=None, form=None, max_time=MAX_TIME, insecure=None):
    """The curl command line for one request. `insecure` None reads SPLUNK_VERIFY_TLS."""
    insecure = (not verify_tls()) if insecure is None else insecure
    argv = ["curl", "-sS", "--max-time", str(int(max_time))]
    if insecure:
        argv.append("--insecure")
    if method not in ("GET", "POST") or (method == "POST" and not form):
        argv += ["-X", method]
    argv += [
        "--variable",
        "%SPLUNK_URL",
        "--variable",
        "%SPLUNK_AUTHORIZATION",
        "--expand-url",
        url_for(path, params),
        "-H",
        "Accept: application/json",
        "--expand-header",
        "Authorization: {{SPLUNK_AUTHORIZATION:trim}}",
    ]
    for key, value in form or []:
        argv += ["--data-urlencode", f"{key}={value}"]
    argv += ["-w", "\n%{http_code}"]
    return argv


def call(ctx, method, path, params=None, form=None, max_time=MAX_TIME):
    """(JSON document, HTTP status) of one request; raises RwError for anything but a 2xx."""
    argv = argv_for(method, path, params, form, max_time)
    try:
        result = ctx.run(argv, timeout=max_time + _SLACK, check=False)
    except subprocess.TimeoutExpired:
        raise RwError("timeout", f"Splunk did not answer within {int(max_time)}s") from None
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
        if result.returncode in (35, 51, 58, 60, 77, 83, 90, 91):
            raise RwError(
                "unreachable",
                f"{stderr} (TLS: if Splunk's management port uses its default self-signed certificate, set the "
                "connection's verifyTls to false)",
            )
        raise RwError("unreachable", stderr)
    raw, _, status = (result.stdout or "").rstrip().rpartition("\n")
    status = status.strip()
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        if status and not status.startswith("2"):
            code = "unreachable" if status.startswith("5") else _code(status)
            raise RwError(code, f"Splunk answered HTTP {status}", details={"status": int(status)}) from None
        raise RwError("internal", f"Splunk answered HTTP {status} with a body that is not JSON") from None
    if status.startswith("5"):
        text = _message(doc, status)
        lowered = text.lower()
        code = "rate_limited" if status == "503" and ("concurrent" in lowered or "quota" in lowered) else "unreachable"
        raise RwError(code, text, details={"status": int(status)})
    if not status.startswith("2"):
        raise RwError(_code(status), _message(doc, status), details={"status": int(status or 0)})
    if not isinstance(doc, dict):
        raise RwError("internal", "Splunk's answer is not a JSON object")
    return doc, status


def rest_get(ctx, path, params=None, max_time=MAX_TIME):
    """GET <path> (services/... or servicesNS/...); the JSON object (an Atom feed as JSON: entry, paging)."""
    doc, _ = call(ctx, "GET", path, params, max_time=max_time)
    return doc


def entries(doc):
    """The feed's entries as [(name, content, acl)]."""
    out = []
    for entry in doc.get("entry") or []:
        if isinstance(entry, dict) and entry.get("name") is not None:
            out.append((str(entry["name"]), entry.get("content") or {}, entry.get("acl") or {}))
    return out


def total_of(doc, default):
    paging = doc.get("paging") if isinstance(doc.get("paging"), dict) else {}
    total = paging.get("total")
    return total if isinstance(total, int) else default


def oneshot(ctx, query, earliest, latest, count, max_time=MAX_TIME, extra=None):
    """Run one search to completion (POST services/search/v2/jobs, exec_mode=oneshot) and return
    {fields, results, messages}. `count` is the most results Splunk returns (0: all). The v2 endpoint takes the
    search in the body; current Splunk turns the v1 search endpoints off by default."""
    form = [
        ("search", query),
        ("exec_mode", "oneshot"),
        ("earliest_time", earliest),
        ("latest_time", latest),
        ("count", str(int(count))),
    ]
    form += list(extra or [])
    doc, _ = call(ctx, "POST", "services/search/v2/jobs", form=form, max_time=max_time)
    fields = []
    for field in doc.get("fields") or []:
        name = field.get("name") if isinstance(field, dict) else field
        if isinstance(name, str):
            fields.append(name)
    results = [r for r in doc.get("results") or [] if isinstance(r, dict)]
    return {"fields": fields, "results": results, "messages": messages_of(doc)}


def job_results(ctx, sid, count, max_time=MAX_TIME):
    """The results of an existing search job (a scheduled search's or an alert's artifact)."""
    doc = rest_get(ctx, f"services/search/v2/jobs/{segment(sid)}/results", {"count": int(count)}, max_time)
    fields = []
    for field in doc.get("fields") or []:
        name = field.get("name") if isinstance(field, dict) else field
        if isinstance(name, str):
            fields.append(name)
    results = [r for r in doc.get("results") or [] if isinstance(r, dict)]
    return {"fields": fields, "results": results, "messages": messages_of(doc)}
