"""api-get: one GET of an allow-listed xMatters REST API v1 read path, bounded. The explore task.

The allow-list is here in code, not in an input: events and what they notified, groups and
on-call schedules, people, roles, workflows (plans, forms), sites, services and incidents. Never
reachable: the OAuth token endpoint, devices (phone numbers and addresses), workflow endpoints
and constants (they hold integration credentials), imports, uploads and security audits. Nothing
but GET is sent.
"""

import json
import re
import urllib.parse

from . import client
from .errors import RwError

_ID = r"[^/?#{}\x00-\x1f]{1,256}"  # one segment: an id, a number or a name with spaces
ALLOWED = [
    re.compile(p)
    for p in (
        r"events",
        rf"events/{_ID}",
        rf"events/{_ID}/annotations",
        rf"events/{_ID}/annotations/{_ID}",
        rf"events/{_ID}/user-deliveries",
        r"event-suppressions",
        r"audits",
        r"groups",
        rf"groups/{_ID}",
        rf"groups/{_ID}/members",
        rf"groups/{_ID}/supervisors",
        rf"groups/{_ID}/shifts",
        rf"groups/{_ID}/shifts/{_ID}",
        rf"groups/{_ID}/shifts/{_ID}/members",
        rf"groups/{_ID}/occurrences",
        r"on-call",
        r"on-call-summary",
        r"people",
        rf"people/{_ID}",
        rf"people/{_ID}/group-memberships",
        rf"people/{_ID}/supervisors",
        r"roles",
        r"plans",
        rf"plans/{_ID}",
        rf"plans/{_ID}/forms",
        rf"plans/{_ID}/forms/{_ID}",
        r"forms",
        rf"forms/{_ID}",
        rf"forms/{_ID}/response-options",
        r"sites",
        rf"sites/{_ID}",
        r"services",
        rf"services/{_ID}",
        r"incidents",
        rf"incidents/{_ID}",
    )
]
DENIED_HINT = (
    "api-get reads only events (and their annotations and user-deliveries), event-suppressions, "
    "audits, groups (members, supervisors, shifts, occurrences), on-call, on-call-summary, people "
    "(group-memberships, supervisors), roles, plans, forms, sites, services and incidents under /api/xm/1"
)
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9._]{0,63}$")
MAX_PARAMS = 20


def normalize(path):
    """The path relative to /api/xm/1, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/api/xm/1/", "api/xm/1/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    path = path.rstrip("/")
    segments = [urllib.parse.unquote(p) for p in path.split("/")]
    if any(s in ("", ".", "..") or "/" in s for s in segments) or "{{" in path:
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    if not any(p.fullmatch(path) for p in ALLOWED):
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
        if isinstance(value, dict):
            raise RwError("invalid_input", f"query parameter {key} must be a string, a number or a list")
        if isinstance(value, list):
            out[str(key)] = [str(v) for v in value if v is not None]
        else:
            out[str(key)] = "" if value is None else value
    return out


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end
    of its `data` list (and other top-level lists). `omitted` counts the dropped items per list."""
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
    # Each segment is re-encoded, so a name with spaces (a group) reaches the API as one segment.
    encoded = "/".join(client.segment(urllib.parse.unquote(p)) for p in path.split("/"))
    doc = client.get(ctx, encoded, clean_params(params))
    doc, omitted = bound(doc, max_bytes)
    return {"path": f"/api/xm/1/{path}", "truncated": bool(omitted), "omitted": omitted, "body": doc}
