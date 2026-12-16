"""api-get: one GET of an allow-listed Alertmanager API v2 read path, bounded. The explore task.

The allow-list is here in code, not in an input: status, receivers, alerts, alerts/groups, silences
and silence/<id>. Nothing but GET is sent, so no alert is posted and no silence is created or
expired. Alertmanager prints secrets in status's configuration as <secret> itself.
"""

import json
import re

from . import client
from .errors import RwError

ALLOWED = [
    re.compile(p)
    for p in (
        r"status",
        r"receivers",
        r"alerts",
        r"alerts/groups",
        r"silences",
        r"silence/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
    )
]
DENIED_HINT = "api-get reads only status, receivers, alerts, alerts/groups, silences and silence/<id> under /api/v2"
_PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
MAX_PARAMS = 20
MAX_VALUES = 50


def normalize(path):
    """The path relative to /api/v2, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/api/v2/", "api/v2/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    path = path.rstrip("/")
    if ".." in path or not any(p.fullmatch(path) for p in ALLOWED):
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    return path


def clean_params(params):
    """(name, value) pairs; a list value repeats the name (filter=a&filter=b)."""
    if params is None:
        return []
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise RwError("invalid_input", f"params must be an object of at most {MAX_PARAMS} query parameters")
    out = []
    for key, value in params.items():
        if not _PARAM.match(str(key)):
            raise RwError("invalid_input", f"query parameter name {key!r} is not allowed")
        values = value if isinstance(value, list) else [value]
        if len(values) > MAX_VALUES:
            raise RwError("invalid_input", f"query parameter {key} has more than {MAX_VALUES} values")
        for v in values:
            if isinstance(v, (dict, list)):
                raise RwError("invalid_input", f"query parameter {key} must be a string, a number or a list of them")
            out.append((str(key), "" if v is None else str(v).lower() if isinstance(v, bool) else str(v)))
    return out


def _size(doc):
    return len(json.dumps(doc, separators=(",", ":")))


def bound(data, max_bytes):
    """(data, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of
    the list (alerts, groups, silences) or of an object's longest lists. `omitted` counts them."""
    omitted = {}
    if _size(data) <= max_bytes:
        return data, omitted
    if isinstance(data, list):
        items = list(data)
        while items and _size(items) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted["body"] = omitted.get("body", 0) + drop
        data = items
    elif isinstance(data, dict):
        data = dict(data)
        for key in sorted((k for k, v in data.items() if isinstance(v, list)), key=lambda k: -len(data[k])):
            items = list(data[key])
            while items and _size(data) > max_bytes:
                drop = max(1, len(items) // 4)
                items = items[:-drop]
                omitted[key] = omitted.get(key, 0) + drop
                data[key] = items
    if _size(data) > max_bytes:
        raise RwError("invalid_input",
                      f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request")
    return data, omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    body = client.get(ctx, path, clean_params(params))
    body, omitted = bound(body, max_bytes)
    return {"path": f"/api/v2/{path}", "truncated": bool(omitted), "omitted": omitted, "body": body}
