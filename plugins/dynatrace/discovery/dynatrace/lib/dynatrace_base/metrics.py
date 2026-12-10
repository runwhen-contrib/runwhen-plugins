"""Metrics v2: find metric descriptors, query data points.

https://docs.dynatrace.com/docs/dynatrace-api/environment-api/metric-v2
"""

from . import client
from .errors import RwError
from .util import clamp, iso, text, timeframe

PAGE_SIZE = 500
DESCRIPTOR_FIELDS = "+displayName,+description,+unit,+entityType,+aggregationTypes,+dimensionDefinitions"
MAX_SERIES = 100
MAX_POINTS = 1440


def descriptor(metric):
    return {
        "metricId": metric.get("metricId") or "",
        "displayName": metric.get("displayName") or "",
        "description": metric.get("description") or "",
        "unit": metric.get("unit") or "",
        "entityType": [t for t in metric.get("entityType") or [] if isinstance(t, str)],
        "aggregationTypes": [t for t in metric.get("aggregationTypes") or [] if isinstance(t, str)],
        "dimensions": [
            d.get("key") for d in metric.get("dimensionDefinitions") or [] if isinstance(d, dict) and d.get("key")
        ],
    }


def list_metrics(ctx, metric_selector, text_query, limit):
    limit = clamp(limit, 1, PAGE_SIZE, "limit")
    params = {
        "metricSelector": text(metric_selector, "metricSelector", required=False),
        "text": text(text_query, "text", required=False, limit=200),
        "fields": DESCRIPTOR_FIELDS,
        "pageSize": limit,
    }
    doc = client.get(ctx, "metrics", params)
    rows = [descriptor(m) for m in doc.get("metrics") or [] if isinstance(m, dict)]
    total = doc.get("totalCount") if isinstance(doc.get("totalCount"), int) else len(rows)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def _summary(values):
    numbers = [v for v in values if isinstance(v, (int, float))]
    if not numbers:
        return {"min": None, "max": None, "avg": None, "last": None}
    return {
        "min": min(numbers),
        "max": max(numbers),
        "avg": round(sum(numbers) / len(numbers), 4),
        "last": next((v for v in reversed(values) if isinstance(v, (int, float))), None),
    }


def query_metrics(ctx, metric_selector, entity_selector, since, until, resolution):
    metric_selector = text(metric_selector, "metricSelector")
    params = {
        "metricSelector": metric_selector,
        "entitySelector": text(entity_selector, "entitySelector", required=False),
        "from": timeframe(since, "from") or "now-2h",
        "to": timeframe(until, "to"),
        "resolution": text(resolution, "resolution", required=False, limit=16),
    }
    doc = client.get(ctx, "metrics/query", params)
    results = []
    for result in doc.get("result") or []:
        if not isinstance(result, dict):
            continue
        series = []
        for data in (result.get("data") or [])[:MAX_SERIES]:
            stamps = (data.get("timestamps") or [])[-MAX_POINTS:]
            values = (data.get("values") or [])[-MAX_POINTS:]
            series.append(
                {
                    "dimensions": data.get("dimensionMap") or {},
                    "timestamps": [iso(t) for t in stamps],
                    "values": values,
                    "summary": _summary(values),
                }
            )
        results.append(
            {
                "metricId": result.get("metricId") or "",
                "series": series,
                "seriesOmitted": max(len(result.get("data") or []) - MAX_SERIES, 0),
                "warnings": [w for w in result.get("warnings") or [] if isinstance(w, str)],
            }
        )
    if not results:
        raise RwError("not_found", f"no data for {metric_selector}")
    return {"resolution": doc.get("resolution") or "", "results": results}
