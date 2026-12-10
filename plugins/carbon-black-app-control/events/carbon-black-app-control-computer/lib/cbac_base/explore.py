"""api-get: one GET of an allow-listed App Control REST API v1 read object, bounded. The explore task.

The allow-list is here in code, not in an input: objects that hold inventory, policy, rule and
event data. Objects that expose credentials or account secrets (user, whoAmI: password hashes,
MFA seeds; serverConfig, connector, notifier, identityProvider, clientRegistrationCode: integration
keys and settings) and binary downloads (fileUpload, certificateBinary) are never reachable, and
nothing but GET is sent.
"""

import json
import re

from . import client
from .errors import RwError

OBJECTS = (
    "computer",
    "policy",
    "event",
    "internalEvent",
    "approvalRequest",
    "fileCatalog",
    "fileInstance",
    "fileInstanceGroup",
    "fileInstanceDeleted",
    "fileRule",
    "fileAnalysis",
    "pendingAnalysis",
    "publisher",
    "publisherCertificate",
    "certificate",
    "scriptRule",
    "trustedDirectory",
    "trustedUser",
    "updater",
    "rapidConfig",
    "driftReport",
    "driftReportContents",
    "meteredExecution",
    "device",
    "deviceRule",
    "serverPerformance",
    "userGroup",
    "grantedUserPolicyPermission",
)
_ID = r"[A-Za-z0-9_.\-]{1,128}"
ALLOWED = [re.compile(rf"(?:{'|'.join(OBJECTS)})(?:/{_ID})?")]
DENIED_HINT = "api-get reads only these App Control objects (and <object>/<id>): " + ", ".join(OBJECTS)
PARAMS = {"q", "limit", "offset", "sort", "group", "groupType", "groupStep", "expand"}
MAX_PARAMS = 20
MAX_LIMIT = 1000


def normalize(path):
    """The path relative to /api/bit9platform/v1, or RwError(invalid_input) when it is not allowed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    for prefix in ("/api/bit9platform/v1/", "api/bit9platform/v1/", "/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    path = path.rstrip("/")
    if ".." in path or not any(p.fullmatch(path) for p in ALLOWED):
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    return path


def clean_params(params, collection=True):
    """[(name, value)]: q may be a string or a list of conditions (ANDed); limit defaults to 100
    and is at most 1000 (-1 asks for {"count": n}; 0, "all", is refused: page with offset)."""
    if params is None:
        params = {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise RwError("invalid_input", f"params must be an object of at most {MAX_PARAMS} query parameters")
    out = []
    for key, value in params.items():
        if key not in PARAMS:
            raise RwError("invalid_input", f"query parameter {key!r} is not allowed: use {', '.join(sorted(PARAMS))}")
        values = value if isinstance(value, list) else [value]
        if len(values) > MAX_PARAMS or any(isinstance(v, (dict, list)) for v in values):
            raise RwError("invalid_input", f"query parameter {key} must be a string, a number or a list of strings")
        if key != "q" and len(values) != 1:
            raise RwError("invalid_input", f"only q may repeat, got a list for {key}")
        for v in values:
            if v is None or v == "":
                continue
            out.append((key, "true" if v is True else "false" if v is False else str(v)))
    limits = [v for k, v in out if k == "limit"]
    if limits:
        try:
            limit = int(limits[0])
        except ValueError:
            raise RwError("invalid_input", f"limit must be an integer, got {limits[0]!r}") from None
        if limit == 0 or limit < -1 or limit > MAX_LIMIT:
            raise RwError("invalid_input", f"limit must be -1 (count only) or 1..{MAX_LIMIT}; page with offset")
    elif collection:
        out.append(("limit", "100"))
    return out


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of
    the list (or of an object's longest lists). `omitted` counts the dropped items per list."""
    omitted = {}
    size = lambda d: len(json.dumps(d, separators=(",", ":")))  # noqa: E731
    if size(doc) <= max_bytes:
        return doc, omitted
    if isinstance(doc, list):
        items = list(doc)
        while items and size(items) > max_bytes:
            drop = max(1, len(items) // 4)
            items = items[:-drop]
            omitted["items"] = omitted.get("items", 0) + drop
        doc = items
    elif isinstance(doc, dict):
        doc = dict(doc)
        for key in sorted((k for k, v in doc.items() if isinstance(v, list)), key=lambda k: -len(doc[k])):
            items = list(doc[key])
            while items and size(doc) > max_bytes:
                drop = max(1, len(items) // 4)
                items = items[:-drop]
                omitted[key] = omitted.get(key, 0) + drop
                doc[key] = items
    if size(doc) > max_bytes:
        raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}) even cut; narrow the request")
    return doc, omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    doc = client.get(ctx, path, clean_params(params, collection="/" not in path))
    doc, omitted = bound(doc, max_bytes)
    return {
        "path": f"/api/bit9platform/v1/{path}",
        "truncated": bool(omitted),
        "omitted": omitted,
        "count": len(doc) if isinstance(doc, list) else None,
        "body": doc,
    }
