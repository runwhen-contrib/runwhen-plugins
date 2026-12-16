"""api-get: one GET of an allow-listed UFM read path, bounded. The explore task.

The allow-list is here in code, not in an input: inventory, state, events, alarms, telemetry and
monitoring reads. Access tokens, users, roles, credentials, certificates, SMTP and backups are never
reachable, and nothing but GET is sent. A path may carry any of UFM's three prefixes (/ufmRest,
/ufmRestV2, /ufmRestV3) or none: it is sent under the prefix the connection's auth method uses.
"""

import json
import re

from . import client
from .errors import RwError

_SEG = r"[A-Za-z0-9_.:\-]{1,128}"
ALLOWED = [
    re.compile(p)
    for p in (
        r"resources/systems",
        rf"resources/systems/{_SEG}",
        r"resources/ports",
        rf"resources/ports/{_SEG}(,{_SEG}){{0,49}}",
        r"resources/links",
        r"resources/modules",
        rf"resources/modules/{_SEG}",
        r"app/events",
        r"app/events/[0-9]{1,12}",
        r"app/alarms",
        r"app/alarms/[0-9]{1,12}",
        r"app/unhealthy_ports",
        rf"app/unhealthy_ports/{_SEG}",
        r"app/unhealthy_devices",
        rf"app/unhealthy_devices/{_SEG}",
        r"app/ufm_version",
        r"app/ufm_config",
        r"app/non_optimal_ports",
        r"periodic_health",
        r"periodic_health/last_report",
        r"periodic_health/[0-9]{1,12}",
        r"system_monitoring/events_counters",
        r"system_monitoring/metrics",
        r"telemetry",
        r"monitoring/attributes",
        r"monitoring/inventory",
        r"monitoring/inventory/count",
        r"monitoring/congestion",
    )
]
DENIED_HINT = (
    "api-get reads only resources/systems|ports|links|modules, app/events|alarms|unhealthy_ports|"
    "unhealthy_devices|ufm_version|ufm_config|non_optimal_ports, periodic_health (reports), "
    "system_monitoring/events_counters|metrics, telemetry and monitoring/attributes|inventory|congestion"
)
_PREFIX = re.compile(r"^/?ufmRest(V2|V3)?/")
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,63}$")
MAX_PARAMS = 20


def normalize(path):
    """The path relative to the API prefix, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    path = _PREFIX.sub("", path).strip("/")
    if ".." in path or "//" in path or not any(p.fullmatch(path) for p in ALLOWED):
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
        if isinstance(value, list):
            value = client.list_param(value)
        elif isinstance(value, dict):
            raise RwError("invalid_input", f"query parameter {key} must be a string, a number or a list")
        elif isinstance(value, bool):
            value = "true" if value else "false"
        out[str(key)] = "" if value is None else str(value)
    return out


def _size(doc):
    return len(json.dumps(doc, separators=(",", ":")))


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of
    the top-level list, or of an object's longest lists. `omitted` counts the dropped items."""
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
    if isinstance(doc, dict):
        doc = dict(doc)
        lists = sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k]))
        for key in lists:
            items = list(doc[key])
            while items and _size(doc) > max_bytes:
                drop = max(1, len(items) // 4)
                items = items[:-drop]
                omitted[key] = omitted.get(key, 0) + drop
                doc[key] = items
        if _size(doc) <= max_bytes:
            return doc, omitted
    raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow the request")


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    doc = client.get(ctx, path, clean_params(params))
    doc, omitted = bound(doc, max_bytes)
    return {"path": path, "truncated": bool(omitted), "omitted": omitted, "body": doc}
