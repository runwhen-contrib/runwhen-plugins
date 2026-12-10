"""Items and their data: find-items, get-history, get-trends.

An item is one metric a host collects (system.cpu.util, vm.memory.utilization, agent.ping, ...).
history.get reads the raw values, kept for the item's history period (often 7 to 90 days);
trend.get reads hourly min/avg/max for numeric items, kept much longer (often a year).
history.get needs the item's value type (`history`), so both tasks read the item first.

https://www.zabbix.com/documentation/6.4/en/manual/api/reference/item/get
https://www.zabbix.com/documentation/6.4/en/manual/api/reference/history/get
https://www.zabbix.com/documentation/6.4/en/manual/api/reference/trend/get
"""

from . import client
from .errors import RwError
from .util import (
    NUMERIC_VALUE_TYPES,
    VALUE_TYPES,
    clamp,
    is_id,
    iso,
    number,
    period_seconds,
    text,
    when,
)

ITEM_FIELDS = ["itemid", "hostid", "name", "key_", "value_type", "units", "delay", "history", "trends",
               "status", "state", "error", "lastclock", "lastvalue", "prevvalue"]
MAX_ITEMS = 1000
MAX_POINTS = 10000


def compact(row):
    hosts = [h for h in row.get("hosts") or [] if isinstance(h, dict)]
    host = hosts[0] if hosts else {}
    return {
        "itemid": str(row.get("itemid") or ""),
        "hostid": str(row.get("hostid") or host.get("hostid") or ""),
        "host": str(host.get("host") or ""),
        "hostName": str(host.get("name") or ""),
        "name": str(row.get("name") or ""),
        "key": str(row.get("key_") or ""),
        "valueType": VALUE_TYPES.get(str(row.get("value_type")), str(row.get("value_type") or "")),
        "units": str(row.get("units") or ""),
        "delay": str(row.get("delay") or ""),
        "history": str(row.get("history") or ""),
        "trends": str(row.get("trends") or ""),
        "enabled": str(row.get("status") or "0") == "0",
        "supported": str(row.get("state") or "0") == "0",
        "error": str(row.get("error") or ""),
        "lastClock": iso(row.get("lastclock")),
        "lastValue": str(row.get("lastvalue") or ""),
        "prevValue": str(row.get("prevvalue") or ""),
    }


def _host_param(host):
    """item.get's host filter: hostids for a hostid, `host` for a technical name."""
    host = text(host, "host", required=False, limit=255)
    if not host:
        return {}
    return {"hostids": [host]} if is_id(host) else {"host": host}


def find_items(ctx, host, key, name, limit):
    """Items by host and key or name (substring; `*` wildcards), with their last values."""
    limit = clamp(limit, 1, MAX_ITEMS, "limit")
    key = text(key, "key", required=False, limit=255)
    name = text(name, "name", required=False, limit=255)
    params = {
        "output": ITEM_FIELDS,
        "selectHosts": ["hostid", "host", "name"],
        "sortfield": "name",
        "limit": limit + 1,
    }
    params.update(_host_param(host))
    if not params.get("hostids") and not params.get("host") and not key and not name:
        raise RwError("invalid_input", "give a host, a key or a name: listing every item of the server is not useful")
    search = {}
    if key:
        search["key_"] = key
    if name:
        search["name"] = name
    if search:
        params.update({"search": search, "searchWildcardsEnabled": True})
    found = client.rows(ctx, "item.get", params)
    items = [compact(r) for r in found[:limit]]
    return {"count": len(items), "more": len(found) > limit, "items": items}


def resolve_item(ctx, item, host):
    """One item row from an itemid, or a key on a host."""
    item = text(item, "item", limit=255)
    params = {"output": ITEM_FIELDS, "selectHosts": ["hostid", "host", "name"]}
    if is_id(item):
        params["itemids"] = [item]
    else:
        where = _host_param(host)
        if not where:
            raise RwError("invalid_input", f"item {item!r} is a key: give the host too, or pass the itemid")
        params.update(where)
        params["filter"] = {"key_": [item]}
    found = client.rows(ctx, "item.get", params)
    if not found:
        where = f" on host {host}" if not is_id(item) else ""
        raise RwError("not_found", f"no item {item!r}{where} (or this user cannot read its host)")
    return found[0]


def _stats(values):
    numbers = [v for v in values if isinstance(v, (int, float))]
    if not numbers:
        return None
    return {
        "min": min(numbers),
        "max": max(numbers),
        "avg": round(sum(numbers) / len(numbers), 6),
        "first": numbers[0],
        "last": numbers[-1],
    }


def _window(since, until, default_since, now_s):
    start = when(since or default_since, "since", now_s)
    end = when(until, "until", now_s)
    if end is not None and start is not None and end < start:
        raise RwError("invalid_input", "until is before since")
    return start, end


def get_history(ctx, item, host, since, until, limit):
    """The item's raw values in a timeframe (default the last hour), oldest first, at most `limit`
    (the newest ones when there are more)."""
    limit = clamp(limit, 1, MAX_POINTS, "limit")
    now_s = int(ctx.now().timestamp())
    row = resolve_item(ctx, item, host)
    start, end = _window(since, until, "now-1h", now_s)
    value_type = str(row.get("value_type") or "3")
    params = {
        "history": int(value_type) if value_type.isdigit() else 3,
        "itemids": [str(row["itemid"])],
        "output": ["clock", "value"],
        "time_from": start,
        "sortfield": "clock",
        "sortorder": "DESC",
        "limit": limit,
    }
    if end is not None:
        params["time_till"] = end
    found = client.rows(ctx, "history.get", params)
    numeric = value_type in NUMERIC_VALUE_TYPES
    points = []
    for point in reversed(found):
        value = number(point.get("value")) if numeric else str(point.get("value") or "")
        points.append({"clock": iso(point.get("clock")), "value": value})
    out = {
        "item": compact(row),
        "from": iso(start),
        "till": iso(end if end is not None else now_s),
        "count": len(points),
        "truncated": len(found) >= limit,
        "stats": _stats([p["value"] for p in points]) if numeric else None,
        "points": points,
    }
    kept = period_seconds(row.get("history"))
    if kept and start is not None and now_s - start > kept:
        out["note"] = (
            f"the item keeps history for {row.get('history')}: values before that are gone; "
            "get-trends has hourly min/avg/max for longer periods"
        )
    return out


def get_trends(ctx, item, host, since, until, limit):
    """Hourly min/avg/max of a numeric item in a timeframe (default the last 7 days), oldest first."""
    limit = clamp(limit, 1, MAX_POINTS, "limit")
    now_s = int(ctx.now().timestamp())
    row = resolve_item(ctx, item, host)
    if str(row.get("value_type")) not in NUMERIC_VALUE_TYPES:
        kind = VALUE_TYPES.get(str(row.get("value_type")), "?")
        raise RwError("invalid_input", f"item {row.get('itemid')} holds {kind} values: only numeric items have trends")
    start, end = _window(since, until, "now-7d", now_s)
    params = {
        "itemids": [str(row["itemid"])],
        "output": ["itemid", "clock", "num", "value_min", "value_avg", "value_max"],
        "time_from": start,
        "limit": limit,
    }
    if end is not None:
        params["time_till"] = end
    found = client.rows(ctx, "trend.get", params)
    found.sort(key=lambda t: int(number(t.get("clock")) or 0))
    points = [
        {
            "clock": iso(t.get("clock")),
            "min": number(t.get("value_min")),
            "avg": number(t.get("value_avg")),
            "max": number(t.get("value_max")),
            "num": int(number(t.get("num")) or 0),
        }
        for t in found
    ]
    weights = [(p["avg"], p["num"]) for p in points if isinstance(p["avg"], (int, float)) and p["num"]]
    stats = None
    if points:
        mins = [p["min"] for p in points if isinstance(p["min"], (int, float))]
        maxs = [p["max"] for p in points if isinstance(p["max"], (int, float))]
        total = sum(n for _, n in weights)
        stats = {
            "min": min(mins) if mins else None,
            "max": max(maxs) if maxs else None,
            "avg": round(sum(a * n for a, n in weights) / total, 6) if total else None,
        }
    return {
        "item": compact(row),
        "from": iso(start),
        "till": iso(end if end is not None else now_s),
        "count": len(points),
        "truncated": len(found) >= limit,
        "stats": stats,
        "points": points,
    }
