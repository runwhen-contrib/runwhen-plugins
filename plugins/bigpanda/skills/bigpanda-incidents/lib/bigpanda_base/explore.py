"""api-get: one GET of an allow-listed BigPanda v2.0 read path, bounded. The explore task.

The allow-list is here in code, not in an input: environments, incidents (with alerts), incident tags,
incident tag definitions and incident activities. API keys, users, roles, integrations (which hold
webhook credentials) and every other path are never reachable, and nothing but GET is sent.
`{environmentId}` in a path stands for the connection's own environment.
"""

import json
import re

from . import client
from .errors import RwError

_ID = r"[A-Za-z0-9_.:\-]{1,128}"
_ENV = rf"(?:{_ID}|\{{environmentId\}})"
ALLOWED = [
    re.compile(p)
    for p in (
        r"environments",
        rf"environments/{_ENV}",
        rf"environments/{_ENV}/incidents",
        rf"environments/{_ENV}/incidents/{_ID}",
        rf"environments/{_ENV}/incidents/{_ID}/tags",
        rf"environments/{_ENV}/incidents/{_ID}/tags/{_ID}",
        rf"incidents/{_ID}/activities",
        r"incidents/tags/definitions",
        rf"incidents/tags/definitions/{_ID}",
    )
]
DENIED_HINT = (
    "api-get reads only environments, environments/<id>, environments/<id>/incidents[/<id>[/tags[/<tag>]]], "
    "incidents/<id>/activities and incidents/tags/definitions[/<id>] under /resources/v2.0"
)
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9._]{0,63}$")
MAX_PARAMS = 20
PLACEHOLDER = "{environmentId}"


def normalize(path):
    """The path relative to /resources/v2.0, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/resources/v2.0/", "resources/v2.0/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    path = path.rstrip("/")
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
        if isinstance(value, bool):
            value = "true" if value else "false"
        out[str(key)] = "" if value is None else str(value)
    return out


def _size(doc):
    return len(json.dumps(doc, separators=(",", ":")))


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of its
    longest top-level lists (or of the answer itself, when it is a list)."""
    omitted = {}
    if _size(doc) <= max_bytes:
        return doc, omitted
    if isinstance(doc, list):
        items = list(doc)
        while items and _size(items) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted["$"] = omitted.get("$", 0) + drop
        return items, omitted
    doc = dict(doc)
    lists = sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k]))
    for key in lists:
        items = list(doc[key])
        while items and _size(doc) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted[key] = omitted.get(key, 0) + drop
            doc[key] = items
    if _size(doc) > max_bytes:
        raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request")
    return doc, omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    shown = f"/resources/v2.0/{path}"
    sent = path.replace(PLACEHOLDER, client.CONNECTION_ENVIRONMENT)
    doc = client.get(ctx, sent, clean_params(params))
    doc, omitted = bound(doc, max_bytes)
    return {"path": shown, "truncated": bool(omitted), "omitted": omitted, "body": doc}
