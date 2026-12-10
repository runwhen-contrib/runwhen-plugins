"""The computer.disconnected event: a state-diff poll of disconnected agents.

App Control has no "changed since" query on a computer's connection and pushes nothing, so the
poll reads the disconnected set and diffs it against the ids the cursor remembers:

- `created` for a computer disconnected now that the previous poll did not see disconnected
  (version: its lastPollDate, the last time it reached the server);
- `closed` for one the previous poll saw disconnected that is connected again, deleted or
  uninstalled now (version: its lastPollDate, later than the created one when it reconnected);
- `deleted` for one App Control no longer returns at all.

The computers that left the set are read back by id (`q=id:a|b|c`, without the subscription
filter), so a filter change or a computer moving policy never looks like a reconnect. With no
cursor the poll reads the disconnected set, emits nothing and remembers it, so a new subscription
starts from the present. `self` is always false: the plugin never writes.
"""

import json

from . import client
from .computers import compact
from .errors import RwError
from .util import escape, millis, stamp

CURSOR_VERSION = 1
MAX_IDS = 5000
PAGE_SIZE = 500
ID_BATCH = 50
MAX_EVENTS = 500
BASE = ("connected:false", "deleted:false", "uninstalled:false")


def envelope(computer, kind, version):
    state = (
        "deleted" if computer.get("deleted") else
        "uninstalled" if computer.get("uninstalled") else
        "connected" if computer.get("connected") else "disconnected"
    )
    subject = {
        "type": "computer",
        "key": str(computer["id"]),
        "external_id": computer.get("name") or str(computer["id"]),
        "title": (computer.get("name") or str(computer["id"]))[:512],
        "state": state,
    }
    match = {}
    for name, key in (("policy", "policyName"), ("computerName", "name"), ("domain", "domain"), ("computerTag", "computerTag")):
        if computer.get(key):
            match[name] = computer[key]
    return {"subject": subject, "kind": kind, "self": False, "version": version, "match": match, "payload": computer}


def parse_cursor(cursor):
    """(poll time ms, disconnected ids) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        at = int(state["at"])
        down = [int(i) for i in state.get("down") or []]
        if state.get("v") != CURSOR_VERSION or at <= 0:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise RwError("invalid_input", "cursor is not a computer.disconnected cursor") from None
    return at, down


def make_cursor(at_ms, ids):
    ids = sorted(set(int(i) for i in ids))[:MAX_IDS]
    return json.dumps({"v": CURSOR_VERSION, "at": at_ms, "down": ids}, separators=(",", ":"))


def pushdown(filter_):
    """q conditions from the subscriptions' filter hint (policy, computerTag); the platform
    matches every event afterwards, so unknown names are ignored."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    out = []
    for name, field in (("policy", "policyName"), ("computerTag", "computerTag")):
        values = filter_.get(name) or []
        values = [values] if isinstance(values, str) else values
        values = [escape(v) for v in values if str(v).strip()]
        if values:
            out.append(f"{field}:{'|'.join(values)}")
    return out


def by_ids(ctx, ids):
    """{id: computer} for these ids, read in batches of q=id:a|b|c."""
    found = {}
    ids = sorted(set(ids))
    for i in range(0, len(ids), ID_BATCH):
        chunk = ids[i : i + ID_BATCH]
        rows = client.get(ctx, "computer", [("q", "id:" + "|".join(str(x) for x in chunk)), ("limit", str(len(chunk)))])
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and isinstance(row.get("id"), int):
                found[row["id"]] = row
    return found


def poll(ctx, cursor, filter_, max_items):
    """(events oldest first, next cursor)."""
    now = millis(ctx.now())
    before = parse_cursor(cursor)[1] if cursor else None
    conds = list(BASE) + pushdown(filter_)
    rows, more = client.collect(ctx, "computer", conds, "id ASC", PAGE_SIZE, max_items)
    current = {r["id"]: r for r in rows if isinstance(r.get("id"), int)}
    if before is None:
        return [], make_cursor(now, current)

    known = set(before)
    last_read = max(current) if current else 0
    events = []
    for cid, row in current.items():
        if cid not in known:
            view = compact(row)
            events.append(envelope(view, "created", view["lastPollDate"] or stamp(ctx.now())))

    # Ids the previous poll had that this one did not return. When the read was cut short, an id
    # past the last one read is unknown, not gone: keep it.
    left = [i for i in known if i not in current and not (more and i > last_read)]
    kept = [i for i in known if i not in current and more and i > last_read]
    still_down = []
    if left:
        now_rows = by_ids(ctx, left)
        for cid in left:
            row = now_rows.get(cid)
            if row is None:
                gone = compact({"id": cid, "deleted": True})
                events.append(envelope(gone, "deleted", stamp(ctx.now())))
                continue
            view = compact(row)
            if not view["connected"] and not view["deleted"] and not view["uninstalled"]:
                still_down.append(cid)  # still disconnected, outside this poll's filter now
                continue
            # Reconnected: its new lastPollDate is later than the created version. Deleted or
            # uninstalled while offline: lastPollDate did not move, so the poll time is the version.
            version = view["lastPollDate"] if view["connected"] and view["lastPollDate"] else stamp(ctx.now())
            events.append(envelope(view, "closed", version))
    events.sort(key=lambda e: (e["version"], e["subject"]["key"]))
    down = set(current) | set(kept) | set(still_down)
    # At most MAX_EVENTS per run: a created left out is forgotten (it is emitted next run), a
    # closed or deleted left out is remembered (it is checked again next run).
    for extra in events[MAX_EVENTS:]:
        key = int(extra["subject"]["key"])
        if extra["kind"] == "created":
            down.discard(key)
        else:
            down.add(key)
    return events[:MAX_EVENTS], make_cursor(now, down)
