"""PromQL: instant and range queries with bounded series and samples, and metric names with metadata.

https://prometheus.io/docs/prometheus/latest/querying/api/#expression-queries
"""

import re

from . import client
from .errors import RwError
from .util import api_time, clamp, duration, epoch, fmt_seconds, iso, moment, number, sample, step_text, text

MAX_QUERY = 20000
# Prometheus refuses a range query of more than 11,000 points per series.
SERVER_MAX_POINTS = 11000
NICE_STEPS = (15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)


def _histogram(raw):
    """A native histogram sample ([t, {count, sum, buckets}]) as {count, sum}."""
    if not isinstance(raw, dict):
        return None
    return {"count": number(raw.get("count")), "sum": number(raw.get("sum"))}


def _vector_item(item):
    labels = dict(item.get("metric") or {})
    if "histogram" in item:
        point = item.get("histogram") or [None, None]
        return {"labels": labels, "value": None, "histogram": _histogram(point[1] if len(point) > 1 else None)}
    point = item.get("value") or [None, None]
    return {"labels": labels, **sample(point[1] if len(point) > 1 else None)}


def instant(ctx, query, at, max_series):
    """One instant query at `at` (default now): every series' labels and value, at most `max_series`."""
    query = text(query, "query", limit=MAX_QUERY)
    max_series = clamp(max_series, 1, 10000, "maxSeries")
    t = moment(at, epoch(ctx.now()), "time")
    data, warnings = client.get(ctx, "query", [("query", query), ("time", api_time(t))])
    if not isinstance(data, dict):
        raise RwError("internal", "Prometheus's query answer has no data object")
    kind = data.get("resultType") or ""
    result = data.get("result")
    if kind in ("scalar", "string"):
        point = result if isinstance(result, list) else [None, None]
        items = [{"labels": {}, **sample(point[1] if len(point) > 1 else None)}]
        if kind == "string":
            items = [{"labels": {}, "value": None, "raw": str(point[1] if len(point) > 1 else "")}]
    else:
        items = [_vector_item(i) for i in result or [] if isinstance(i, dict)]
        if kind == "matrix":
            # a range selector at the top level (`up[5m]`): keep each series' last sample
            items = []
            for series in result or []:
                values = series.get("values") or []
                last = values[-1] if values else [None, None]
                items.append({"labels": dict(series.get("metric") or {}), **sample(last[1]),
                              "samples": len(values)})
    return {
        "query": query,
        "time": iso(t),
        "resultType": kind,
        "total": len(items),
        "omitted": max(len(items) - max_series, 0),
        "series": items[:max_series],
        "warnings": warnings,
    }


def auto_step(start, end, max_points):
    """The smallest nice step that keeps a range at or under `max_points` points."""
    want = (end - start) / max(1, max_points)
    for step in NICE_STEPS:
        if step >= want:
            return float(step)
    return float(max(86400, int(want) + 1))


def summarize(points):
    values = [v for _, v in points if v is not None]
    if not values:
        return {"count": 0, "first": None, "last": None, "min": None, "max": None, "avg": None}
    return {
        "count": len(values),
        "first": values[0],
        "last": values[-1],
        "min": min(values),
        "max": max(values),
        "avg": sum(values) / len(values),
    }


def range_query(ctx, query, start, end, step, max_series, max_points):
    """A range query: per series its labels, a summary (first, last, min, max, avg) and the points
    ([UTC seconds, value]). The step grows to keep each series at or under `max_points`."""
    query = text(query, "query", limit=MAX_QUERY)
    max_series = clamp(max_series, 1, 1000, "maxSeries")
    max_points = clamp(max_points, 2, SERVER_MAX_POINTS, "maxPoints")
    now = epoch(ctx.now())
    t_end = moment(end, now, "end")
    t_start = moment(start or "1h", now, "start")
    if t_start >= t_end:
        raise RwError("invalid_input", f"start ({iso(t_start)}) must be before end ({iso(t_end)})")
    auto = auto_step(t_start, t_end, max_points)
    step_s = max(duration(step, "step"), auto) if str(step or "").strip() else auto
    if step_s <= 0:
        raise RwError("invalid_input", "step must be positive")
    params = [("query", query), ("start", api_time(t_start)), ("end", api_time(t_end)), ("step", step_text(step_s))]
    data, warnings = client.get(ctx, "query_range", params)
    if not isinstance(data, dict):
        raise RwError("internal", "Prometheus's query_range answer has no data object")
    rows = []
    for series in data.get("result") or []:
        if not isinstance(series, dict):
            continue
        points = [[float(p[0]), number(p[1])] for p in series.get("values") or [] if isinstance(p, list) and len(p) > 1]
        for p in series.get("histograms") or []:
            if isinstance(p, list) and len(p) > 1:
                points.append([float(p[0]), (_histogram(p[1]) or {}).get("count")])
        points.sort(key=lambda p: p[0])
        rows.append({"labels": dict(series.get("metric") or {}), "summary": summarize(points), "points": points})
    return {
        "query": query,
        "start": iso(t_start),
        "end": iso(t_end),
        "step": fmt_seconds(step_s) if step_s >= 1 else step_text(step_s),
        "resultType": data.get("resultType") or "",
        "total": len(rows),
        "omitted": max(len(rows) - max_series, 0),
        "series": rows[:max_series],
        "warnings": warnings,
    }


def _matcher(search):
    """A case-insensitive matcher for metric names: a regular expression, or a plain substring when
    the text is not a valid one."""
    if not search:
        return lambda name: True
    try:
        pattern = re.compile(search, re.IGNORECASE)
        return lambda name: bool(pattern.search(name))
    except re.error:
        lowered = search.lower()
        return lambda name: lowered in name.lower()


def _base(name):
    for suffix in ("_bucket", "_count", "_sum", "_total", "_created", "_info"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def list_metrics(ctx, search, match, lookback, limit):
    """Metric names with series in the lookback window (optionally only those a series selector
    matches), filtered by a regex or substring, with each one's type, help and unit."""
    limit = clamp(limit, 1, 5000, "limit")
    search = text(search, "search", required=False, limit=500)
    match = text(match, "match", required=False, limit=MAX_QUERY)
    now = epoch(ctx.now())
    window = duration(lookback or "1h", "lookback")
    params = [("start", api_time(now - window)), ("end", api_time(now))]
    if match:
        params.append(("match[]", match))
    names, warnings = client.get(ctx, "label/__name__/values", params)
    test = _matcher(search)
    found = sorted(n for n in names or [] if isinstance(n, str) and test(n))

    metadata = {}
    try:
        meta, more = client.get(ctx, "metadata", [])
        warnings += more
        metadata = meta if isinstance(meta, dict) else {}
    except RwError as exc:
        if exc.code not in ("permission_denied", "not_found"):
            raise
        ctx.error(exc.code, f"metric metadata is not readable, so type, help and unit are empty: {exc}",
                  scope="metadata")

    items = []
    for name in found[:limit]:
        entry = metadata.get(name) or metadata.get(_base(name)) or []
        first = entry[0] if entry and isinstance(entry[0], dict) else {}
        items.append({"name": name, "type": first.get("type") or "", "help": first.get("help") or "",
                      "unit": first.get("unit") or ""})
    return {"total": len(found), "omitted": max(len(found) - limit, 0), "items": items, "warnings": warnings}
