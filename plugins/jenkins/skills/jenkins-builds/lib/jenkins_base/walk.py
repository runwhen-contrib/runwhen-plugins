"""Walk a controller's folders and jobs with nested `?tree=` queries, the way python-jenkins does.

One request reads DEPTH levels of items (`jobs[<fields>,jobs[<fields>,...,jobs[name]]]`); a folder at
the last level that holds items is read again from there. Only folders and other ItemGroups export
`jobs`, so an item with a `jobs` list is a folder. Jenkins leaves out the items the identity may not
read, so a walk sees what the connection sees.
"""

from . import client
from .errors import RwError
from .names import item_path
from .util import is_folder

DEPTH = 5


def jobs_tree(fields, depth=DEPTH):
    inner = "jobs[name]"
    for _ in range(max(1, depth)):
        inner = f"jobs[{fields},{inner}]"
    return inner


def _join(parent, name):
    return f"{parent}/{name}" if parent else str(name)


class Walk:
    """items: flat, in walk order; each is the item's fields without `jobs`, with `children` (full
    names) for a folder. complete: every folder in scope was read and nothing was cut."""

    def __init__(self):
        self.items = []
        self.complete = True
        self.reasons = []
        self.requests = 0

    def fail(self, reason):
        self.complete = False
        self.reasons.append(reason)


class _Full(Exception):
    pass


def walk(ctx, roots, fields, max_items, descend=None, depth=DEPTH):
    """Every item under `roots` (folder full names; "" for the whole controller). A named root is
    itself an item of the result. `descend(folder item)` says whether to read a folder's items
    (default yes). An unreadable named root raises; a folder that vanishes or is refused mid-walk
    makes the walk incomplete."""
    result = Walk()
    seen = set()
    queue = [(root or "", True) for root in roots]

    def add(item):
        if len(result.items) >= max_items:
            result.fail(f"more than maxItems ({max_items}) items")
            raise _Full()
        result.items.append(item)

    def visit(entries, parent, level):
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            full = entry.get("fullName") or _join(parent, entry["name"])
            if full in seen:
                continue
            seen.add(full)
            item = {k: v for k, v in entry.items() if k != "jobs"}
            item["fullName"] = full
            if not is_folder(entry):
                add(item)
                continue
            kids = [k for k in entry["jobs"] if isinstance(k, dict) and k.get("name")]
            item["children"] = [k.get("fullName") or _join(full, k["name"]) for k in kids]
            add(item)
            if descend is not None and not descend(item):
                item["expanded"] = False
                continue
            if level < depth:
                visit(kids, full, level + 1)
            elif kids:
                queue.append((full, False))

    try:
        while queue:
            folder, named = queue.pop(0)
            tree = (fields + "," if folder and named else "") + jobs_tree(fields, depth)
            result.requests += 1
            try:
                doc = client.get_json(ctx, item_path(folder) + "/api/json", {"tree": tree})
            except RwError as exc:
                if named:
                    raise
                result.fail(f"reading folder {folder} failed: {exc}")
                continue
            if folder and named:
                if not is_folder(doc):
                    raise RwError("invalid_input", f"{folder} is a job, not a folder")
                if folder not in seen:
                    seen.add(folder)
                    item = {k: v for k, v in doc.items() if k != "jobs"}
                    item["fullName"] = folder
                    item["children"] = [
                        k.get("fullName") or _join(folder, k["name"])
                        for k in doc["jobs"]
                        if isinstance(k, dict) and k.get("name")
                    ]
                    add(item)
            visit(doc.get("jobs") or [], folder, 1)
    except _Full:
        pass
    return result
