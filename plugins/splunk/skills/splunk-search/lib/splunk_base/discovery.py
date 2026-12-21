"""discover: the deployment's indexes, saved searches and the hosts that send events, as an rw.discovery.v1 sync.

Names: an index by its name; a host by its host value; a saved search by its name, or, when the name holds anything
but letters, digits and `_.-~` (Splunk names hold spaces, brackets, `|` and `/`, which a resource path segment may
not), a readable slug with a short hash of the name (resource_name). The display name is the name as Splunk shows
it. The connection is the root (D160), so every chain starts at the discovered type.

Edges come from what the data states: a saved search `searches` the indexes its SPL names (index=..., index IN
(...), wildcards expanded against the indexes found), and a host `sends_to` the indexes | tstats saw its events in.
"""

import hashlib
import re
import time

from . import client, indexes, saved
from .errors import RwError
from .util import as_int, epoch_from, iso_from_epoch, splunk_time

PLATFORM = "splunk"
SOURCE = "splunk/discover"
BATCH = 500
SLUG_CHARS = 80
_UNRESERVED = re.compile(r"^[A-Za-z0-9_.~-]+$")
HOST_QUERY = "| tstats count max(_time) as lastTime min(_time) as firstTime where index=* by host index"


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def resource_name(value):
    """One path segment. A name of unreserved characters only (letters, digits, `_.-~`: index names, most host names,
    EMEA_UK_ISS_NoAuths_10min) is itself. Anything else (Splunk's saved-search names hold spaces, brackets, `|`, `/`
    and `%`) becomes a readable slug, lowercase words joined by `-`, cut to SLUG_CHARS, plus a short hash of the exact
    name so two names that slug alike stay apart:
    "PROD - ISS - Auth decline percentage alert - Clients ALL" -> prod-iss-auth-decline-percentage-alert-clients-all-a2420a.
    Percent encoding made papi encode the `%` again (prod%2520-%2520iss...), which no `name ~` query matches."""
    text = str(value)
    if text and _UNRESERVED.match(text):
        return text
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:SLUG_CHARS].strip("-") or "x"
    return f"{slug}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]}"


def _failed(kind, exc):
    status = (exc.details or {}).get("status")
    if status == 403 or exc.code == "permission_denied":
        return "forbidden", f"listing {kind}s was refused: {exc}"
    return "failed", f"listing {kind}s failed: {exc}"


def read_indexes(ctx, max_items):
    try:
        found, total = indexes.read_all(ctx, max_items)
    except RwError as exc:
        if exc.code in ("invalid_input",):
            raise
        status, reason = _failed("index", exc)
        return [], status, reason
    if total > len(found):
        return found, "failed", (
            f"Splunk has {total} indexes and maxItems is {max_items}: the partition is not complete, so nothing is "
            "swept; raise maxItems"
        )
    return found, "complete", None


def read_saved_searches(ctx, max_items, known):
    try:
        doc = client.rest_get(ctx, saved.LIST_PATH, {"count": max_items})
    except RwError as exc:
        status, reason = _failed("saved search", exc)
        return [], status, reason
    found = [saved.compact(n, c, a, known) for n, c, a in client.entries(doc)]
    total = client.total_of(doc, len(found))
    if total > len(found):
        return found, "failed", (
            f"Splunk has {total} saved searches and maxItems is {max_items}: the partition is not complete, so "
            "nothing is swept; raise maxItems"
        )
    return found, "complete", None


def read_hosts(ctx, max_items, window, timeout):
    """Hosts that sent events to a non-internal index within the window, with the indexes they sent to."""
    try:
        answer = client.oneshot(ctx, HOST_QUERY, window, "now", 0, max_time=timeout)
    except RwError as exc:
        status, reason = _failed("host", exc)
        return [], status, reason
    hosts = {}
    for row in answer["results"]:
        name = str(row.get("host") or "")
        if not name:
            continue
        item = hosts.setdefault(name, {"host": name, "indexes": [], "eventCount": 0, "first": None, "last": None})
        index = str(row.get("index") or "")
        if index and index not in item["indexes"]:
            item["indexes"].append(index)
        item["eventCount"] += as_int(row.get("count"), 0)
        first, last = epoch_from(row.get("firstTime")), epoch_from(row.get("lastTime"))
        if first and (item["first"] is None or first < item["first"]):
            item["first"] = first
        if last and (item["last"] is None or last > item["last"]):
            item["last"] = last
    found = []
    for name in sorted(hosts):
        item = hosts[name]
        found.append(
            {
                "host": name,
                "indexes": sorted(item["indexes"]),
                "eventCount": item["eventCount"],
                "firstEvent": iso_from_epoch(item["first"]),
                "lastEvent": iso_from_epoch(item["last"]),
                "window": window,
            }
        )
    if len(found) > max_items:
        return found[:max_items], "failed", (
            f"{len(found)} hosts sent events in {window} and maxItems is {max_items}: the partition is not "
            "complete, so nothing is swept; raise maxItems or narrow hostWindow"
        )
    return found, "complete", None


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx, max_items, discover_hosts, host_window, timeout):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    window = splunk_time(host_window, "hostWindow", "-7d")
    items, partitions, counts, errors, listing = [], [], {}, [], []

    def record(kind, found, status, reason, to_item):
        partition = {"type": kind, "parentPath": path, "status": status, "count": len(found)}
        if reason:
            partition["reason"] = reason
            code = "permission_denied" if status == "forbidden" else "internal"
            errors.append({"code": code, "message": reason, "scope": kind})
            ctx.error(code, reason, scope=kind)
        partitions.append(partition)
        counts[kind] = len(found)
        for thing in found:
            item = to_item(thing)
            items.append(item)
            listing.append({"type": kind, "name": item["identity"]["chain"][0]["name"], "displayName": item["displayName"]})

    found_indexes, status, reason = read_indexes(ctx, max_items)
    known = [i["name"] for i in found_indexes]
    record(
        "index",
        found_indexes,
        status,
        reason,
        lambda i: {
            "identity": {"platform": PLATFORM, "chain": [{"type": "index", "name": resource_name(i["name"])}]},
            "displayName": i["name"][:255],
            "labels": {"datatype": i["datatype"], "internal": "true" if i["internal"] else "false"},
            "document": i,
        },
    )

    found_saved, status, reason = read_saved_searches(ctx, max_items, known)
    record(
        "saved-search",
        found_saved,
        status,
        reason,
        lambda s: {
            "identity": {"platform": PLATFORM, "chain": [{"type": "saved-search", "name": resource_name(s["name"])}]},
            "displayName": s["name"][:255],
            "labels": {k: v for k, v in (("app", s["app"]), ("owner", s["owner"]), ("alert", "true" if s["alert"] else "false")) if v},
            "document": s,
        },
    )

    if discover_hosts:
        found_hosts, status, reason = read_hosts(ctx, max_items, window, timeout)
        record(
            "host",
            found_hosts,
            status,
            reason,
            lambda h: {
                "identity": {"platform": PLATFORM, "chain": [{"type": "host", "name": resource_name(h["host"])}]},
                "displayName": h["host"][:255],
                "document": h,
            },
        )
    else:
        partitions.append({"type": "host", "parentPath": path, "status": "excluded", "count": 0,
                           "reason": "the discoverHosts setting is off"})

    summary = summarize(counts, partitions, errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {
        "summary": summary,
        "resources": {"total": len(listing), "items": listing[:300], "omitted": max(len(listing) - 300, 0)},
    }
    return outputs, sync
