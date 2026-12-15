"""Scrape targets: per job how many are up or down, and each target's last error and scrape duration.

https://prometheus.io/docs/prometheus/latest/querying/api/#targets
"""

from . import client
from .errors import RwError
from .util import clamp, iso_text, number, text

HEALTH = ("up", "down", "unknown")
_ORDER = {"down": 0, "unknown": 1, "up": 2}


def compact_target(target):
    labels = dict(target.get("labels") or {})
    return {
        "job": labels.pop("job", ""),
        "instance": labels.pop("instance", ""),
        "health": target.get("health") or "unknown",
        "lastError": target.get("lastError") or "",
        "lastScrape": iso_text(target.get("lastScrape")),
        "lastScrapeSeconds": number(target.get("lastScrapeDuration")),
        "scrapeInterval": target.get("scrapeInterval") or "",
        "scrapeTimeout": target.get("scrapeTimeout") or "",
        "scrapePool": target.get("scrapePool") or "",
        "scrapeUrl": target.get("scrapeUrl") or "",
        "labels": labels,
    }


def summarize_jobs(targets):
    jobs = {}
    for t in targets:
        j = jobs.setdefault(t["job"], {"job": t["job"], "targets": 0, "up": 0, "down": 0, "unknown": 0,
                                        "scrapePools": [], "scrapeIntervals": [], "maxScrapeSeconds": None})
        j["targets"] += 1
        j[t["health"] if t["health"] in HEALTH else "unknown"] += 1
        if t["scrapePool"] and t["scrapePool"] not in j["scrapePools"]:
            j["scrapePools"].append(t["scrapePool"])
        if t["scrapeInterval"] and t["scrapeInterval"] not in j["scrapeIntervals"]:
            j["scrapeIntervals"].append(t["scrapeInterval"])
        if t["lastScrapeSeconds"] is not None:
            j["maxScrapeSeconds"] = max(j["maxScrapeSeconds"] or 0.0, t["lastScrapeSeconds"])
    return sorted(jobs.values(), key=lambda j: (-j["down"], j["job"]))


def list_targets(ctx, job, health, max_items):
    """Active scrape targets: a summary per job (targets, up, down, unknown, scrape pools and
    intervals, the slowest last scrape) and the targets themselves, down first, filtered by job and
    health, at most `max_items`. The dropped-target count comes from Prometheus's own tally."""
    max_items = clamp(max_items, 1, 5000, "maxItems")
    health = text(health, "health", required=False).lower()
    if health and health not in HEALTH:
        raise RwError("invalid_input", f"health must be up, down, unknown or empty, got {health!r}")
    jobs_wanted = {j.strip() for j in str(job or "").split(",") if j.strip()}
    data, warnings = client.get(ctx, "targets", [("state", "active")])
    data = data if isinstance(data, dict) else {}
    targets = [compact_target(t) for t in data.get("activeTargets") or [] if isinstance(t, dict)]
    jobs = summarize_jobs(targets)
    if jobs_wanted:
        jobs = [j for j in jobs if j["job"] in jobs_wanted]
    rows = [t for t in targets if (not jobs_wanted or t["job"] in jobs_wanted) and (not health or t["health"] == health)]
    rows.sort(key=lambda t: (_ORDER.get(t["health"], 1), t["job"], t["instance"]))
    dropped = data.get("droppedTargetCounts")
    return {
        "jobs": jobs,
        "droppedTargets": sum(v for v in dropped.values() if isinstance(v, int)) if isinstance(dropped, dict) else None,
        "total": len(rows),
        "omitted": max(len(rows) - max_items, 0),
        "items": rows[:max_items],
        "warnings": warnings,
    }
