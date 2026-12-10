"""Environments API v2: list and get, and the compact environment tasks and discovery return.

https://docs.bigpanda.io/reference/environments-api
"""

from . import client
from .errors import RwError
from .util import iso


def compact(env):
    """An environment as tasks return it. BigPanda's grouping rule is `filter` in the current docs and
    `condition` in the older Environments object; either is returned as `filter`."""
    rule = env.get("filter")
    if rule is None:
        rule = env.get("condition")
    return {
        "id": str(env.get("id") or ""),
        "name": str(env.get("name") or ""),
        "description": str(env.get("description") or ""),
        "type": str(env.get("type") or ""),
        "filter": rule if isinstance(rule, (str, dict)) else ("" if rule is None else str(rule)),
        "starred": bool(env.get("starred")) if "starred" in env else None,
        "createdOn": iso(env.get("created_on")),
        "updatedOn": iso(env.get("updated_on")),
    }


def _items(doc):
    """The environments of a GET /environments answer: a bare list, or a list under items/environments."""
    if isinstance(doc, list):
        return [e for e in doc if isinstance(e, dict) and e.get("id")]
    if isinstance(doc, dict):
        for key in ("items", "environments", "data"):
            if isinstance(doc.get(key), list):
                return [e for e in doc[key] if isinstance(e, dict) and e.get("id")]
    raise RwError("internal", "BigPanda's GET /environments answer is not a list of environments")


def read_all(ctx):
    """Every environment the key can see, as BigPanda returns them."""
    return _items(client.get(ctx, "environments"))


def list_environments(ctx, name_filter=""):
    rows = [compact(e) for e in read_all(ctx)]
    wanted = str(name_filter or "").strip().lower()
    if wanted:
        rows = [r for r in rows if wanted in r["name"].lower() or wanted in r["id"].lower()]
    rows.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return {"total": len(rows), "items": rows}


def get_environment(ctx, environment=""):
    doc = client.get(ctx, f"environments/{client.environment_segment(environment)}")
    if not isinstance(doc, dict) or not doc.get("id"):
        raise RwError("internal", "BigPanda's environment answer has no id")
    return compact(doc)
