"""api-read: one request to an allow-listed Harness read endpoint, bounded. The explore task.

The allow-list is here in code, not in an input. Harness lists with a filter body (pipelines,
executions) are POSTs that read; they are the only POSTs allowed, each with the filterType Harness
wants. Secrets, API keys, tokens, users, delegates' tokens and every write are unreachable.
accountIdentifier and orgIdentifier always come from the connection.
"""

import json
import re

from . import client
from .errors import RwError

_ID = r"[A-Za-z0-9_$.\-]{1,128}"
GET = [
    re.compile(p)
    for p in (
        r"ng/api/projects",
        rf"ng/api/projects/{_ID}",
        r"ng/api/organizations",
        rf"ng/api/organizations/{_ID}",
        rf"pipeline/api/pipelines/{_ID}",
        rf"pipeline/api/pipelines/summary/{_ID}",
        rf"pipeline/api/pipelines/execution/{_ID}",
        rf"pipeline/api/pipelines/execution/v2/{_ID}",
        rf"pipeline/api/pipelines/execution/{_ID}/inputsetYaml",
        r"pipeline/api/inputSets",
        rf"pipeline/api/inputSets/{_ID}",
        r"pipeline/api/triggers",
        rf"pipeline/api/triggers/{_ID}",
        r"ng/api/servicesV2",
        rf"ng/api/servicesV2/{_ID}",
        r"ng/api/environmentsV2",
        rf"ng/api/environmentsV2/{_ID}",
        r"ng/api/infrastructures",
        rf"ng/api/infrastructures/{_ID}",
        r"ng/api/connectors",
        rf"ng/api/connectors/{_ID}",
    )
]
# POST reads: path -> the filterType its body needs.
POST = {
    "pipeline/api/pipelines/list": "PipelineSetup",
    "pipeline/api/pipelines/execution/summary": "PipelineExecution",
}
DENIED_HINT = (
    "api-read reads projects, organizations, pipelines (GET one, POST list), executions (POST "
    "execution/summary, GET execution/{id} and execution/v2/{id}), input sets, triggers, services, "
    "environments, infrastructures and connectors"
)
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9._]{0,63}$")
MAX_PARAMS = 20
FIXED = {"accountIdentifier", "orgIdentifier"}


def normalize(method, path):
    """(method, path relative to the host) or RwError(invalid_input) when not allow-listed."""
    method = str(method or "GET").strip().upper()
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/gateway/", "gateway/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    if ".." in path or "//" in path:
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    if method == "GET":
        if not any(p.fullmatch(path) for p in GET):
            raise RwError("invalid_input", f"GET {path!r} is not allowed: {DENIED_HINT}")
        if path.startswith("pipeline/api/pipelines/") and path.split("/")[3] in ("list", "execution") and path.count("/") == 3:
            raise RwError("invalid_input", f"GET {path!r} is not allowed: {DENIED_HINT}")
        return method, path
    if method == "POST":
        if path not in POST:
            raise RwError("invalid_input", f"POST {path!r} is not allowed: only {', '.join(sorted(POST))} read with POST")
        return method, path
    raise RwError("invalid_input", f"method {method} is not allowed: api-read sends GET, or POST to a list endpoint")


def clean_params(params):
    if params is None:
        return {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise RwError("invalid_input", f"params must be an object of at most {MAX_PARAMS} query parameters")
    out = {}
    for key, value in params.items():
        key = str(key)
        if not _PARAM.match(key):
            raise RwError("invalid_input", f"query parameter name {key!r} is not allowed")
        if key in FIXED:
            raise RwError("invalid_input", f"{key} comes from the connection and cannot be set")
        if isinstance(value, dict):
            raise RwError("invalid_input", f"query parameter {key} must be a string, a number or a list of them")
        if isinstance(value, list):
            if any(isinstance(v, (dict, list)) for v in value):
                raise RwError("invalid_input", f"query parameter {key} must be a list of strings or numbers")
            out[key] = [str(v) for v in value]
        else:
            out[key] = "" if value is None else value
    return out


def clean_body(path, body):
    if body in (None, "", {}):
        body = {}
    if not isinstance(body, dict):
        raise RwError("invalid_input", "body must be a JSON object (the list endpoint's filter)")
    body = dict(body)
    want = POST[path]
    if body.get("filterType") not in (None, want):
        raise RwError("invalid_input", f"{path} takes filterType {want}")
    body["filterType"] = want
    if len(json.dumps(body)) > 20_000:
        raise RwError("invalid_input", "body is larger than 20000 characters")
    return body


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of
    its longest top-level lists (a page's `content` is one). `omitted` counts the dropped items."""
    omitted = {}

    def size(value):
        return len(json.dumps(value, separators=(",", ":"), default=str))

    if size(doc) <= max_bytes:
        return doc, omitted
    if not isinstance(doc, (dict, list)):
        raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}); narrow the request")
    doc = dict(doc) if isinstance(doc, dict) else {"items": list(doc)}
    lists = sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k]))
    for key in lists:
        items = list(doc[key])
        while items and size(doc) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted[key] = omitted.get(key, 0) + drop
            doc[key] = items
    if size(doc) > max_bytes:
        raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request")
    return doc, omitted


def api_read(ctx, method, path, params, body, max_bytes):
    method, path = normalize(method, path)
    params = clean_params(params)
    request_body = clean_body(path, body) if method == "POST" else None
    data = client.call(ctx, method, path, params, body=request_body)
    data, omitted = bound(data if data is not None else {}, max_bytes)
    return {"method": method, "path": f"/{path}", "truncated": bool(omitted), "omitted": omitted, "data": data}
