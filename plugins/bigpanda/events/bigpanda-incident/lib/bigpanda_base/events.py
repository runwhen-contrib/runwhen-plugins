"""The incident.changed event: a poll down BigPanda's newest-change-first search, and the webhook re-fetch.

BigPanda has no "changed since" parameter (`from`/`to` select incidents active in a window), but search
sorts by `last_change`, newest first, by default. A poll reads pages of 10 (alerts expanded) down to its
watermark and classifies each incident that changed against the open ids the cursor remembers:

    active, not known open  -> created     (version: its last_change)
    active, known open      -> updated
    resolved, known open    -> closed
    resolved, never seen    -> nothing     (opened and resolved between polls)

`recent` holds the last_change of every incident seen within `overlap` seconds of the watermark, so a
change indexed late (or several in the watermark's second) is read again without being emitted twice.
"""

import json

from . import client
from .errors import RwError
from .incidents import PAGE_SIZE, compact, last_change, page_items, search_params
from .util import bpql_and, bpql_in, epoch, iso, split, text

CURSOR_VERSION = 1
MAX_OPEN_IDS = 500
MAX_RECENT = 500
MAX_EVENTS = 500
MAX_ALERTS_EVENT = 50
SEVERITIES = ("critical", "warning", "unknown", "ok")


def envelope(payload, kind):
    """An rw.events.v1 envelope. `self` is false: this plugin has no write that could change an incident."""
    match = {
        "host": payload["hosts"],
        "check": payload["checks"],
        "sourceSystem": payload["sourceSystems"],
        "incidentTag": payload["incidentTagList"],
    }
    for name in ("severity", "status"):
        if payload.get(name):
            match[name] = payload[name]
    return {
        "subject": {
            "type": "incident",
            "key": payload["id"],
            "external_id": payload["id"],
            "title": payload["title"],
            "state": payload["status"],
        },
        "kind": kind,
        "self": False,
        "version": payload["lastChange"] or payload["start"] or "",
        "match": match,
        "payload": payload,
    }


def event_payload(incident):
    """compact() plus incidentTagList: each incident tag as `tag_id:value` (one entry per value), the list
    the incidentTag match field reads."""
    payload = compact(incident, MAX_ALERTS_EVENT)
    tags = []
    for key, value in payload["incidentTags"].items():
        for item in value if isinstance(value, list) else [value]:
            tags.append(f"{key}:{item}")
    payload["incidentTagList"] = tags
    return payload


def parse_cursor(cursor):
    """(watermark, open ids, recent {id: last_change}) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        watermark = int(state["lc"])
        opened = [str(i) for i in state.get("open") or []]
        recent = {str(k): int(v) for k, v in (state.get("recent") or {}).items()}
        if state.get("v") != CURSOR_VERSION or watermark < 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RwError("invalid_input", "cursor is not an incident.changed cursor") from None
    return watermark, opened, recent


def make_cursor(watermark, opened, recent, overlap):
    """The next cursor, compact JSON. The open ids keep the newest first and are capped; an id dropped
    from the cap comes back as `created` on its next change, which opens no second run."""
    floor = watermark - overlap
    keep = {k: v for k, v in recent.items() if v >= floor}
    keep = dict(sorted(keep.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_RECENT])
    state = {"v": CURSOR_VERSION, "lc": watermark, "open": list(dict.fromkeys(opened))[:MAX_OPEN_IDS], "recent": keep}
    return json.dumps(state, separators=(",", ":"), sort_keys=False)


def pushdown(filter_):
    """BPQL from the subscriptions' filter hint: severity, host and sourceSystem as `IN [..]` clauses,
    ANDed. Unknown names and severities are ignored; the platform matches every event anyway."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    severity = [v for v in split(filter_.get("severity") or []) if v.lower() in SEVERITIES]
    return bpql_and(
        bpql_in("severity", severity),
        bpql_in("host", split(filter_.get("host") or [])),
        bpql_in("source_system", split(filter_.get("sourceSystem") or [])),
    )


def _read(ctx, environment, query, floor, max_pages):
    """(incidents newest change first, cut_short): pages until one reaches below `floor` or runs out."""
    path = f"environments/{client.environment_segment(environment)}/incidents"
    params = search_params(query=query)
    found = []
    for page in range(1, max(1, int(max_pages)) + 1):
        doc = client.get(ctx, path, dict(params, **({"page": page} if page > 1 else {})))
        batch, total = page_items(doc)
        found.extend(i for i in batch if i.get("id"))
        if not batch or len(batch) < PAGE_SIZE or (total is not None and page * PAGE_SIZE >= total):
            return found, False
        if floor is not None and min(last_change(i) for i in batch) < floor:
            return found, False
    return found, True


def poll(ctx, cursor, filter_, overlap_seconds, max_pages, environment=""):
    """(events oldest change first, next cursor).

    With no cursor: read the newest changes (up to max_pages pages), remember the active ones and the
    watermark, and emit nothing, so a new subscription starts from the present."""
    overlap = max(0, int(overlap_seconds))
    query = pushdown(filter_)
    if not cursor:
        found, _ = _read(ctx, environment, query, None, max_pages)
        watermark = max([last_change(i) for i in found] or [epoch(ctx.now())])
        opened = [str(i["id"]) for i in found if compact(i, 0)["active"]]
        recent = {str(i["id"]): last_change(i) for i in found}
        return [], make_cursor(watermark, opened, recent, overlap)

    watermark, before, recent = parse_cursor(cursor)
    floor = watermark - overlap
    found, _ = _read(ctx, environment, query, floor, max_pages)
    known = list(before)
    known_set = set(before)
    events = []
    newest = watermark
    for incident in found:
        changed = last_change(incident)
        key = str(incident["id"])
        newest = max(newest, changed)
        if changed < floor or recent.get(key) == changed:
            continue
        recent[key] = changed
        payload = event_payload(incident)
        if payload["active"]:
            events.append(envelope(payload, "updated" if key in known_set else "created"))
            if key not in known_set:
                known.insert(0, key)
                known_set.add(key)
        elif key in known_set:
            events.append(envelope(payload, "closed"))
            known_set.discard(key)
            known = [k for k in known if k != key]
    events.sort(key=lambda e: (e["version"], e["subject"]["key"]))
    return events[:MAX_EVENTS], make_cursor(newest, known, recent, overlap)


def get_incident_event(ctx, ref, environment=""):
    """The webhook's re-fetch: one incident as one envelope. A Notifications Webhook v2 call names the
    incident and not what changed, so the re-fetch emits `closed` for a resolved incident and `updated`
    otherwise; the poll stays the source of `created`. The version is its last_change, as the poll's."""
    incident_id = client.segment(text(ref, "ref", limit=128), "ref")
    path = f"environments/{client.environment_segment(environment)}/incidents/{incident_id}"
    doc = client.get(ctx, path, {"expand": "alerts"})
    if not isinstance(doc, dict) or not doc.get("id"):
        raise RwError("internal", f"BigPanda returned no incident for {ref}")
    payload = event_payload(doc)
    return [envelope(payload, "updated" if payload["active"] else "closed")]


__all__ = ["poll", "get_incident_event", "pushdown", "parse_cursor", "make_cursor", "envelope", "iso"]
