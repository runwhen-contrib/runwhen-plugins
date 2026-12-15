"""api-get: one GET of an allow-listed Prometheus HTTP API v1 read path, bounded. The explore task.

The allow-list is here in code, not in an input: only reads. The admin and TSDB APIs
(/api/v1/admin/tsdb/*: snapshot, delete_series, clean_tombstones), remote write and OTLP
(/api/v1/write, /api/v1/otlp), remote read, /federate and the lifecycle endpoints (/-/reload, /-/quit)
are never reachable, and nothing but GET is sent. Prometheus masks secrets in status/config itself.
"""

import json
import re

from . import client
from .errors import RwError

ALLOWED = [
    re.compile(p)
    for p in (
        r"query",
        r"query_range",
        r"query_exemplars",
        r"format_query",
        r"parse_query",
        r"series",
        r"labels",
        r"label/[a-zA-Z_][a-zA-Z0-9_]*/values",
        r"metadata",
        r"targets",
        r"targets/metadata",
        r"scrape_pools",
        r"rules",
        r"alerts",
        r"alertmanagers",
        r"notifications",
        r"status/(buildinfo|runtimeinfo|flags|config|tsdb|walreplay)",
    )
]
DENIED_HINT = (
    "api-get reads only query, query_range, query_exemplars, format_query, parse_query, series, labels, "
    "label/<name>/values, metadata, targets, targets/metadata, scrape_pools, rules, alerts, alertmanagers, "
    "notifications and status/{buildinfo,runtimeinfo,flags,config,tsdb,walreplay} under /api/v1"
)
_PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}(\[\])?$")
MAX_PARAMS = 20
MAX_VALUES = 50


def normalize(path):
    """The path relative to /api/v1, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/api/v1/", "api/v1/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    path = path.rstrip("/")
    if ".." in path or not any(p.fullmatch(path) for p in ALLOWED):
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    return path


def clean_params(params):
    """(name, value) pairs; a list value repeats the name (match[]=a&match[]=b)."""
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
    its longest lists (the data itself, or the lists inside a data object: result, groups,
    activeTargets, alerts). `omitted` counts the dropped items per list."""
    omitted = {}
    if _size(data) <= max_bytes:
        return data, omitted
    if isinstance(data, list):
        items = list(data)
        while items and _size(items) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted["data"] = omitted.get("data", 0) + drop
        return items, omitted
    if isinstance(data, dict):
        data = dict(data)
        lists = sorted((k for k, v in data.items() if isinstance(v, list)), key=lambda k: -len(data[k]))
        for key in lists:
            items = list(data[key])
            while items and _size(data) > max_bytes:
                drop = max(1, len(items) // 4)
                items = items[:-drop]
                omitted[key] = omitted.get(key, 0) + drop
                data[key] = items
    if _size(data) > max_bytes:
        raise RwError(
            "invalid_input",
            f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request",
        )
    return data, omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    data, warnings = client.get(ctx, path, clean_params(params))
    data, omitted = bound(data, max_bytes)
    return {"path": f"/api/v1/{path}", "truncated": bool(omitted), "omitted": omitted, "warnings": warnings,
            "data": data}
