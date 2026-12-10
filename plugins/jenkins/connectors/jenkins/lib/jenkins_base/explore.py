"""api-get: one GET of an allow-listed Jenkins read path, bounded. The explore task.

The allow-list is here in code, not in an input: only the JSON remote-access API of items, builds,
views, the queue and agents, plus two plugin read APIs (JUnit's testReport, Pipeline Stage View's
wfapi). The script console, configuration (config.xml, /configure, /manage), credentials, users,
system information and logs are never reachable, and nothing but GET is sent.
"""

import json
import re

from . import client
from .errors import RwError

_SEG = r"[^/?#\s]+"
_JOB = rf"(?:job/{_SEG}/)+"
_BUILD = r"(?:[0-9]+|lastBuild|lastCompletedBuild|lastFailedBuild|lastStableBuild|lastSuccessfulBuild|lastUnstableBuild|lastUnsuccessfulBuild)"
_VIEW = rf"(?:view/{_SEG}/)+"
ALLOWED = [
    re.compile(p)
    for p in (
        r"api/json",
        r"me/api/json",
        r"whoAmI/api/json",
        r"queue/api/json",
        r"queue/item/[0-9]+/api/json",
        r"computer/api/json",
        rf"computer/{_SEG}/api/json",
        r"overallLoad/api/json",
        rf"{_VIEW}api/json",
        rf"{_JOB}api/json",
        rf"{_JOB}{_VIEW}api/json",
        rf"{_JOB}{_BUILD}/api/json",
        rf"{_JOB}{_BUILD}/testReport/api/json",
        rf"{_JOB}{_BUILD}/wfapi/describe",
        rf"{_JOB}wfapi/runs",
    )
]
DENIED_HINT = (
    "api-get reads only api/json of the controller, items (job/...), builds (job/.../<number or "
    "permalink>), views, queue, computer (agents), me and whoAmI, plus a build's testReport/api/json "
    "and the Pipeline wfapi (wfapi/describe, wfapi/runs)"
)
PARAMS = {"tree", "depth"}
MAX_DEPTH = 2


def normalize(path):
    """The path relative to JENKINS_URL, or RwError(invalid_input) when it is not allow-listed."""
    path = str(path or "").strip()
    if "?" in path or "#" in path:
        raise RwError("invalid_input", "put query parameters in `params`, not in `path`")
    path = path.strip("/")
    if not path:
        path = "api/json"
    if ".." in path.split("/") or "%2e%2e" in path.lower() or "//" in path:
        raise RwError("invalid_input", f"path {path!r} is not allowed")
    if not any(p.fullmatch(path) for p in ALLOWED):
        raise RwError("invalid_input", f"path {path!r} is not allowed: {DENIED_HINT}")
    return path


def clean_params(params):
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise RwError("invalid_input", "params must be an object such as {\"tree\": \"jobs[name,color]\"}")
    out = {}
    for key, value in params.items():
        if key not in PARAMS:
            raise RwError("invalid_input", f"query parameter {key!r} is not allowed; use {', '.join(sorted(PARAMS))}")
        if isinstance(value, (dict, list)) or value is None:
            raise RwError("invalid_input", f"query parameter {key} must be a string or a number")
        out[key] = str(value)
    if "depth" in out:
        if not out["depth"].isdigit() or int(out["depth"]) > MAX_DEPTH:
            raise RwError("invalid_input", f"depth must be 0 to {MAX_DEPTH}; ask for more with `tree`")
    if len(out.get("tree", "")) > 4000:
        raise RwError("invalid_input", "tree is longer than 4000 characters")
    return out


def bound(doc, max_bytes):
    """(doc, omitted): the answer cut to about `max_bytes` of JSON by dropping items from the end of
    its longest top-level lists. `omitted` counts the dropped items per list."""
    omitted = {}
    if len(json.dumps(doc, separators=(",", ":"))) <= max_bytes:
        return doc, omitted
    wrapped = isinstance(doc, list)
    doc = {"items": list(doc)} if wrapped else dict(doc)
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
            f"the answer is larger than maxBytes ({max_bytes}) even with its lists cut; narrow it with `tree`",
        )
    return (doc["items"] if wrapped else doc), omitted


def api_get(ctx, path, params, max_bytes):
    path = normalize(path)
    answer = client.request(ctx, "/" + path, clean_params(params))
    try:
        doc = json.loads(answer.body)
    except ValueError:
        raise RwError("internal", f"Jenkins answered /{path} with a body that is not JSON") from None
    if not isinstance(doc, (dict, list)):
        raise RwError("internal", f"Jenkins answered /{path} with a JSON {type(doc).__name__}")
    doc, omitted = bound(doc, max_bytes)
    return {"path": "/" + path, "jenkinsVersion": answer.version, "truncated": bool(omitted), "omitted": omitted, "body": doc}
