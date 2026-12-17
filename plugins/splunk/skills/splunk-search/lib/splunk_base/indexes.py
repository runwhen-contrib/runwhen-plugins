"""Indexes (data/indexes) and what feeds them (| tstats by host, sourcetype or source)."""

import re

from . import client
from .errors import RwError
from .util import as_bool, as_int, clamp, duration_seconds, epoch, epoch_from, iso_from_epoch, spl_value, splunk_time, text

LIST_PATH = "services/data/indexes"
MAX_ITEMS = 5000
_INDEX = re.compile(r"^[A-Za-z0-9_*][A-Za-z0-9_\-*]{0,79}$")
BY = ("host", "sourcetype", "source")


def compact(name, content):
    frozen = as_int(content.get("frozenTimePeriodInSecs"))
    return {
        "name": name,
        "datatype": str(content.get("datatype") or "event"),
        "disabled": as_bool(content.get("disabled")),
        "internal": name.startswith("_"),
        "eventCount": as_int(content.get("totalEventCount"), 0),
        "sizeMB": as_int(content.get("currentDBSizeMB"), 0),
        "earliestEvent": iso_from_epoch(epoch_from(content.get("minTime"))),
        "latestEvent": iso_from_epoch(epoch_from(content.get("maxTime"))),
        "retentionDays": round(frozen / 86400, 1) if frozen else None,
    }


def read_all(ctx, max_items):
    """(indexes as compact dicts, total Splunk reports). datatype=all: event and metrics indexes."""
    doc = client.rest_get(ctx, LIST_PATH, {"count": max_items, "datatype": "all"})
    found = [compact(n, c) for n, c, _ in client.entries(doc)]
    return found, client.total_of(doc, len(found))


def list_indexes(ctx, name_contains, include_internal, limit):
    limit = clamp(limit, 1, 1000, "limit")
    needle = text(name_contains, "nameContains", required=False).lower()
    found, total = read_all(ctx, MAX_ITEMS)
    items = [
        i for i in found
        if (not needle or needle in i["name"].lower()) and (include_internal or not i["internal"])
    ]
    items.sort(key=lambda i: i["name"])
    return {
        "total": len(items),
        "omitted": max(len(items) - limit, 0),
        "complete": total <= len(found),
        "items": items[:limit],
    }


def index_name(value, name="index"):
    value = text(value, name, limit=80)
    if not _INDEX.match(value):
        raise RwError("invalid_input", f"{name} must be an index name (letters, digits, _ and -, * as a wildcard); got {value!r}")
    return value


def activity_rows(rows, key, now_epoch):
    """tstats rows {key, count, lastTime, firstTime} as items, quietest first."""
    items = []
    for row in rows:
        last = epoch_from(row.get("lastTime"))
        items.append(
            {
                key: row.get(key) or "",
                "count": as_int(row.get("count"), 0),
                "firstEvent": iso_from_epoch(row.get("firstTime")),
                "lastEvent": iso_from_epoch(last),
                "quietSeconds": max(int(now_epoch - last), 0) if last else None,
            }
        )
    items.sort(key=lambda i: (-(i["quietSeconds"] or 0), str(i[key])))
    return items


def index_activity(ctx, index, by, since, quiet_for, limit, timeout):
    index = index_name(index)
    by = text(by, "by", required=False) or "host"
    if by not in BY:
        raise RwError("invalid_input", f"by must be one of {', '.join(BY)}; got {by!r}")
    since = splunk_time(since, "since", "-24h")
    quiet = duration_seconds(quiet_for, "quietFor")
    limit = clamp(limit, 1, 5000, "limit")
    query = (
        f"| tstats count max(_time) as lastTime min(_time) as firstTime where index={spl_value(index)} by {by}"
    )
    answer = client.oneshot(ctx, query, since, "now", 0, max_time=timeout)
    items = activity_rows(answer["results"], by, epoch(ctx.now()))
    if quiet:
        items = [i for i in items if (i["quietSeconds"] or 0) >= quiet]
    return {
        "index": index,
        "by": by,
        "since": since,
        "query": query,
        "total": len(items),
        "omitted": max(len(items) - limit, 0),
        "items": items[:limit],
        "messages": answer["messages"],
    }
