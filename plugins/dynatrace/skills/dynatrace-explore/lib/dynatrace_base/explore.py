"""api-get: one GET of an allow-listed Environment API v2 read path, bounded. The explore task.

The allow-list is here in code, not in an input: only reads of monitoring data. Token, settings
and credential-vault paths are never reachable, and nothing but GET is sent.
"""

import json
import re

from . import client
from .errors import RwError

_ID = r"[A-Za-z0-9_.:\-]{1,256}"
ALLOWED = [
    re.compile(p)
    for p in (
        r"problems",
        rf"problems/{_ID}",
        r"entities",
        rf"entities/{_ID}",
        r"entityTypes",
        rf"entityTypes/{_ID}",
        r"events",
        rf"events/{_ID}",
        r"eventTypes",
        rf"eventTypes/{_ID}",
        r"eventProperties",
        r"metrics",
        r"metrics/query",
        rf"metrics/{_ID}",
        r"slo",
        rf"slo/{_ID}",
        r"securityProblems",
        rf"securityProblems/{_ID}",
        r"auditlogs",
        rf"auditlogs/{_ID}",
        r"logs/search",
        r"logs/aggregate",
    )
]
DENIED_HINT = (
    "api-get reads only problems, entities, entityTypes, events, eventTypes, eventProperties, "
    "metrics, slo, securityProblems, auditlogs and logs/search|aggregate under /api/v2"
)
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9._]{0,63}$")
MAX_PARAMS = 20


def normalize(path):
    """The path relative to /api/v2, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/api/v2/", "api/v2/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    if ".." in path or not any(p.fullmatch(path) for p in ALLOWED):
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    return path


def clean_params(params):
    if params is None:
        return {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise RwError("invalid_input", f"params must be an object of at most {MAX_PARAMS} query parameters")
    out = {}
    for key, value in params.items():
        if not _PARAM.match(str(key)):
            raise RwError("invalid_input", f"query parameter name {key!r} is not allowed")
        if isinstance(value, (dict, list)):
            raise RwError("invalid_input", f"query parameter {key} must be a string or a number")
        out[str(key)] = "" if value is None else str(value)
    return out


def bound(doc, max_bytes):
    """(doc, omitted): the response cut to about `max_bytes` of JSON by dropping items from the
    end of its longest top-level lists. `omitted` counts the dropped items per list."""
    omitted = {}
    if len(json.dumps(doc, separators=(",", ":"))) <= max_bytes:
        return doc, omitted
    doc = dict(doc)
    lists = sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k]))
    for key in lists:
        items = list(doc[key])
        while items and len(json.dumps(doc, separators=(",", ":"))) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted[key] = omitted.get(key, 0) + drop
            doc[key] = items
    if len(json.dumps(doc, separators=(",", ":"))) > max_bytes:
        raise RwError(
            "invalid_input",
            f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request",
        )
    return doc, omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    doc = client.get(ctx, path, clean_params(params))
    doc, omitted = bound(doc, max_bytes)
    return {"path": f"/api/v2/{path}", "truncated": bool(omitted), "omitted": omitted, "body": doc}
