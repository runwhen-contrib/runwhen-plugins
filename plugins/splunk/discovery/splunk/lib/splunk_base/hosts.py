"""Hosts that send events: when each was last heard from (| metadata type=hosts), and one host's activity by index
and sourcetype over time (| tstats)."""

import re

from . import client
from .errors import RwError
from .indexes import activity_rows, index_name
from .util import as_int, clamp, duration_seconds, epoch, epoch_from, iso_from_epoch, spl_value, splunk_time, text

_SPAN = re.compile(r"^[1-9][0-9]*(s|m|h|d)$")


def list_hosts(ctx, index, since, quiet_for, name_contains, limit, timeout):
    index = index_name(index or "*")
    since = splunk_time(since, "since", "-7d")
    quiet = duration_seconds(quiet_for, "quietFor")
    needle = text(name_contains, "nameContains", required=False).lower()
    limit = clamp(limit, 1, 5000, "limit")
    query = f"| metadata type=hosts index={spl_value(index)}"
    answer = client.oneshot(ctx, query, since, "now", 0, max_time=timeout)
    now = epoch(ctx.now())
    items = []
    for row in answer["results"]:
        host = str(row.get("host") or "")
        if needle and needle not in host.lower():
            continue
        last = epoch_from(row.get("lastTime"))
        quiet_s = max(int(now - last), 0) if last else None
        if quiet and (quiet_s or 0) < quiet:
            continue
        items.append(
            {
                "host": host,
                "eventCount": as_int(row.get("totalCount"), 0),
                "firstEvent": iso_from_epoch(row.get("firstTime")),
                "lastEvent": iso_from_epoch(last),
                "lastIndexed": iso_from_epoch(row.get("recentTime")),
                "quietSeconds": quiet_s,
            }
        )
    items.sort(key=lambda i: (-(i["quietSeconds"] or 0), i["host"]))
    return {
        "index": index,
        "since": since,
        "query": query,
        "total": len(items),
        "omitted": max(len(items) - limit, 0),
        "items": items[:limit],
        "messages": answer["messages"],
    }


def host_activity(ctx, host, since, span, timeout):
    host = text(host, "host", limit=512)
    since = splunk_time(since, "since", "-24h")
    span = text(span, "span", required=False) or "1h"
    if not _SPAN.match(span):
        raise RwError("invalid_input", f"span must be a bucket size such as 5m, 1h or 1d; got {span!r}")
    where = f"index=* host={spl_value(host)}"
    by_source = client.oneshot(
        ctx,
        f"| tstats count max(_time) as lastTime min(_time) as firstTime where {where} by index sourcetype",
        since,
        "now",
        0,
        max_time=timeout,
    )
    timeline = client.oneshot(
        ctx, f"| tstats count where {where} by _time span={span}", since, "now", 0, max_time=timeout
    )
    now = epoch(ctx.now())
    sources = []
    for row in by_source["results"]:
        item = activity_rows([row], "sourcetype", now)[0]
        item["index"] = row.get("index") or ""
        sources.append(item)
    sources.sort(key=lambda i: (-(i["quietSeconds"] or 0), i["index"], i["sourcetype"]))
    buckets = [
        {"time": iso_from_epoch(epoch_from(row.get("_time"))) or str(row.get("_time") or ""), "count": as_int(row.get("count"), 0)}
        for row in timeline["results"]
    ]
    buckets.sort(key=lambda b: b["time"])
    lasts = [epoch_from(s["lastEvent"]) for s in sources if s["lastEvent"]]
    last = max(lasts) if lasts else None
    return {
        "host": host,
        "since": since,
        "span": span,
        "lastEvent": iso_from_epoch(last),
        "quietSeconds": max(int(now - last), 0) if last else None,
        "sources": sources,
        "timeline": buckets,
        "messages": by_source["messages"] + timeline["messages"],
    }
