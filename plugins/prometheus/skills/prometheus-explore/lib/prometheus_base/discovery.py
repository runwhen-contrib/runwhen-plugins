"""discover: the server's scrape jobs, as an rw.discovery.v1 sync.

A job is the `job` label every scraped series carries: low-cardinality, changed when someone adds a
scrape config or ServiceMonitor, and the natural place to attach a skill or a note (the DCGM
exporter, BNK's OTEL collector, node-exporter). It is read with two instant queries over `up`,
`count by (job) (up)` and `sum by (job) (up)`, so discovery needs only the query API and works the
same against Prometheus, Thanos, Mimir or a managed service. The resource name is the job,
percent-encoded into one path segment when it holds `/`, `%` or whitespace.
"""

import time
import urllib.parse

from . import client
from .errors import RwError
from .util import api_time, epoch, number

PLATFORM = "prometheus"
SOURCE = "prometheus/discover"
BATCH = 500
TOTAL = "count by (job) (up)"
UP = "sum by (job) (up)"


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def resource_name(job):
    """One path segment for a job: the job itself, or percent-encoded when it holds `/`, `%` or space."""
    job = str(job)
    if job and not any(c in job for c in "/%") and not any(c.isspace() for c in job):
        return job
    return urllib.parse.quote(job, safe="-._~:@")


def _by_job(ctx, query, now):
    data, _ = client.get(ctx, "query", [("query", query), ("time", api_time(now))])
    out = {}
    for item in (data or {}).get("result") or []:
        if not isinstance(item, dict):
            continue
        job = (item.get("metric") or {}).get("job")
        value = number((item.get("value") or [None, None])[1])
        if job and value is not None:
            out[job] = int(value)
    return out


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def discover(ctx, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    now = epoch(ctx.now())
    errors, status, reason = [], "complete", None
    try:
        totals = _by_job(ctx, TOTAL, now)
        ups = _by_job(ctx, UP, now)
    except RwError as exc:
        if (exc.details or {}).get("status") in (401, 403):
            totals, ups, status, reason = {}, {}, "forbidden", f"querying up was refused: {exc}"
        elif exc.code in ("invalid_input", "permission_denied"):
            raise
        else:
            totals, ups, status, reason = {}, {}, "failed", f"querying up failed: {exc}"
    jobs = sorted(totals)
    if len(jobs) > max_items:
        status, reason = "failed", (
            f"{len(jobs)} scrape jobs and maxItems is {max_items}: the partition is not complete, so nothing is "
            "swept; raise maxItems"
        )
        jobs = jobs[:max_items]
    partition = {"type": "job", "parentPath": path, "status": status, "count": len(jobs)}
    if reason:
        partition["reason"] = reason
        code = "permission_denied" if status == "forbidden" else "internal"
        errors.append({"code": code, "message": reason, "scope": "job"})
        ctx.error(code, reason, scope="job")

    items, listing = [], []
    for job in jobs:
        total, up = totals[job], ups.get(job, 0)
        doc = {"job": job, "targets": total, "up": up, "down": max(total - up, 0)}
        items.append({
            "identity": {"platform": PLATFORM, "chain": [{"type": "job", "name": resource_name(job)}]},
            "displayName": job[:255],
            "document": doc,
        })
        listing.append(doc)

    summary = summarize({"job": len(jobs)}, [partition], errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": [partition], "summary": summary},
    }
    outputs = {"summary": summary, "jobs": {"total": len(listing), "omitted": max(len(listing) - 200, 0),
                                           "items": listing[:200]}}
    return outputs, sync
