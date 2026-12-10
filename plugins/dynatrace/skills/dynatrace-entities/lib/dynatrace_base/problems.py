"""Problems v2: list and get, the compact problem an agent reads, and the problem.changed event.

https://docs.dynatrace.com/docs/dynatrace-api/environment-api/problems-v2/problems
"""

import json

from . import client
from .errors import RwError
from .util import (
    clamp,
    criterion,
    entity_ref,
    iso,
    join,
    millis,
    quote,
    tag_strings,
    text,
    timeframe,
    zone_names,
)

PAGE_SIZE = 500  # the API's maximum
STATUSES = ("open", "closed")
SEVERITIES = (
    "AVAILABILITY",
    "ERROR",
    "PERFORMANCE",
    "RESOURCE_CONTENTION",
    "CUSTOM_ALERT",
    "MONITORING_UNAVAILABLE",
    "INFO",
)
IMPACTS = ("APPLICATION", "SERVICES", "INFRASTRUCTURE", "ENVIRONMENT")
DETAIL_FIELDS = "evidenceDetails,impactAnalysis,recentComments"
MAX_EVIDENCE = 50
CURSOR_VERSION = 1
MAX_OPEN_IDS = 500


def compact(problem):
    """The problem as tasks and events return it: what an engineer looks at, flat where possible."""
    root = entity_ref(problem.get("rootCauseEntity"))
    out = {
        "problemId": problem.get("problemId") or "",
        "displayId": problem.get("displayId") or "",
        "title": problem.get("title") or "",
        "status": problem.get("status") or "",
        "severityLevel": problem.get("severityLevel") or "",
        "impactLevel": problem.get("impactLevel") or "",
        "startTime": iso(problem.get("startTime")),
        "endTime": iso(problem.get("endTime")),
        "rootCauseEntity": root,
        "rootCauseEntityType": root["type"] if root else None,
        "affectedEntities": [e for e in map(entity_ref, problem.get("affectedEntities") or []) if e],
        "impactedEntities": [e for e in map(entity_ref, problem.get("impactedEntities") or []) if e],
        "managementZones": zone_names(problem.get("managementZones")),
        "tags": tag_strings(problem.get("entityTags")),
        "alertingProfiles": [
            f["name"] for f in problem.get("problemFilters") or [] if isinstance(f, dict) and f.get("name")
        ],
    }
    return out


def _evidence(details):
    rows = []
    for item in (details or {}).get("details") or []:
        if not isinstance(item, dict):
            continue
        description = ""
        for prop in ((item.get("data") or {}).get("properties")) or []:
            if isinstance(prop, dict) and prop.get("key") == "dt.event.description":
                description = prop.get("value") or ""
        row = {
            "evidenceType": item.get("evidenceType") or "",
            "displayName": item.get("displayName") or "",
            "entity": entity_ref(item.get("entity")),
            "rootCauseRelevant": bool(item.get("rootCauseRelevant")),
            "startTime": iso(item.get("startTime")),
        }
        for key in ("eventType", "unit", "valueBeforeChangePoint", "valueAfterChangePoint"):
            if item.get(key) is not None:
                row[key] = item[key]
        if description:
            row["description"] = description
        rows.append(row)
    return rows[:MAX_EVIDENCE]


def detailed(problem):
    """compact() plus evidence, impacts and recent comments (from fields=evidenceDetails,...)."""
    out = compact(problem)
    out["evidence"] = _evidence(problem.get("evidenceDetails"))
    out["impacts"] = [
        {
            "impactType": i.get("impactType") or "",
            "entity": entity_ref(i.get("impactedEntity")),
            "estimatedAffectedUsers": i.get("estimatedAffectedUsers"),
        }
        for i in ((problem.get("impactAnalysis") or {}).get("impacts")) or []
        if isinstance(i, dict)
    ]
    out["comments"] = [
        {
            "createdAt": iso(c.get("createdAtTimestamp")),
            "author": c.get("authorName") or "",
            "content": c.get("content") or "",
            "context": c.get("context") or "",
        }
        for c in ((problem.get("recentComments") or {}).get("comments")) or []
        if isinstance(c, dict)
    ]
    linked = problem.get("linkedProblemInfo")
    out["linkedProblem"] = (
        {"problemId": linked.get("problemId") or "", "displayId": linked.get("displayId") or ""}
        if isinstance(linked, dict)
        else None
    )
    return out


def selector(status="", severity=(), impact=(), zones=(), extra=""):
    if status and status.lower() not in STATUSES:
        raise RwError("invalid_input", f"status must be open, closed or empty, got {status!r}")
    for value in severity:
        if value not in SEVERITIES:
            raise RwError("invalid_input", f"severity must be one of {', '.join(SEVERITIES)}, got {value!r}")
    for value in impact:
        if value not in IMPACTS:
            raise RwError("invalid_input", f"impact must be one of {', '.join(IMPACTS)}, got {value!r}")
    return join(
        f'status("{status.lower()}")' if status else "",
        criterion("severityLevel", severity),
        criterion("impactLevel", impact),
        criterion("managementZones", zones),
        extra,
    )


def _split(value):
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def list_problems(ctx, status, severity, impact, zone, entity_selector, text_query, since, until, limit):
    """Problems active in the timeframe, newest first, at most `limit`."""
    limit = clamp(limit, 1, PAGE_SIZE, "limit")
    query = text(text_query, "text", required=False, limit=30)
    extra = f"text({quote(query)})" if query else ""
    params = {
        "from": timeframe(since, "from") or "now-24h",
        "to": timeframe(until, "to"),
        "problemSelector": selector(
            text(status, "status", required=False),
            [v.upper() for v in _split(severity)],
            [v.upper() for v in _split(impact)],
            _split(zone),
            extra,
        ),
        "entitySelector": text(entity_selector, "entitySelector", required=False),
        "sort": "-startTime",
        "pageSize": limit,
    }
    doc = client.get(ctx, "problems", params)
    rows = [compact(p) for p in doc.get("problems") or [] if isinstance(p, dict)]
    total = doc.get("totalCount") if isinstance(doc.get("totalCount"), int) else len(rows)
    return {"total": total, "omitted": max(total - len(rows), 0), "items": rows[:limit]}


def resolve_id(ctx, problem):
    """A problemId from a problemId or a display ID (P-12345 or 12345)."""
    problem = text(problem, "problem", limit=256)
    display = problem.upper()
    if display.startswith("P-") or display.isdigit():
        display = display if display.startswith("P-") else f"P-{display}"
        doc = client.get(
            ctx,
            "problems",
            {"problemSelector": f"displayId({quote(display)})", "from": "now-1y", "pageSize": 1},
        )
        found = [p for p in doc.get("problems") or [] if isinstance(p, dict)]
        if not found:
            raise RwError("not_found", f"no problem with display ID {display} in the last year")
        return found[0]["problemId"]
    return problem


def get_problem(ctx, problem):
    problem_id = resolve_id(ctx, problem)
    doc = client.get(ctx, f"problems/{client.segment(problem_id)}", {"fields": DETAIL_FIELDS})
    return detailed(doc)


# --- the problem.changed event ------------------------------------------------------------


def envelope(problem, kind, version):
    """An rw.events.v1 envelope. `self` is false: this plugin has no write that could change a
    problem (see DESIGN.md)."""
    payload = problem
    subject = {
        "type": "problem",
        "key": payload["problemId"],
        "external_id": payload["displayId"],
        "title": payload["title"][:512],
        "state": payload["status"],
    }
    match = {
        "managementZone": payload["managementZones"],
        "tag": payload["tags"],
    }
    for name in ("severityLevel", "impactLevel", "rootCauseEntityType"):
        if payload.get(name):
            match[name] = payload[name]
    return {
        "subject": subject,
        "kind": kind,
        "self": False,
        "version": version,
        "match": match,
        "payload": payload,
    }


def parse_cursor(cursor):
    """(watermark ms, open problem ids) from the opaque cursor."""
    try:
        state = json.loads(cursor)
        at = int(state["at"])
        opened = [str(i) for i in state.get("open") or []]
        if state.get("v") != CURSOR_VERSION or at <= 0:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise RwError("invalid_input", "cursor is not a problem.changed cursor") from None
    return at, opened


def make_cursor(at_ms, open_problems):
    """The next cursor: the poll's time and the problems it saw open, newest first, capped. A
    dropped id is re-emitted as `created` with the same version if it is still open, which the
    platform drops as a repeat."""
    ordered = sorted(open_problems, key=lambda p: (p.get("startTime") or "", p["problemId"]), reverse=True)
    ids = [p["problemId"] for p in ordered][:MAX_OPEN_IDS]
    return json.dumps({"v": CURSOR_VERSION, "at": at_ms, "open": ids}, separators=(",", ":"))


def pushdown(filter_):
    """A problemSelector from the subscriptions' filter hint (managementZone, severityLevel,
    impactLevel); unknown names and values are ignored, the platform matches every event anyway."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    zones = _split(filter_.get("managementZone") or [])
    severity = [v for v in _split(filter_.get("severityLevel") or []) if v in SEVERITIES]
    impact = [v for v in _split(filter_.get("impactLevel") or []) if v in IMPACTS]
    return selector("", severity, impact, zones)


def poll(ctx, cursor, filter_, overlap_minutes, max_pages):
    """(events oldest first, next cursor).

    With no cursor: read the problems open now and remember them, emit nothing, so a new
    subscription starts from the present. Otherwise read every problem active since the last poll
    (minus `overlap_minutes`, for clock skew and late detection), then emit `created` for a problem
    open now that the last poll did not see open (version: its start time), and `closed` for one
    the last poll saw open that is closed now (version: its end time). Nothing else changes a v2
    problem visibly; merges arrive through the webhook as `updated`."""
    now = millis(ctx.now())
    selector_text = pushdown(filter_)
    if not cursor:
        params = {"problemSelector": join('status("open")', selector_text), "from": "now-30d", "pageSize": PAGE_SIZE}
        found, _, _ = client.pages(ctx, "problems", params, "problems", max_pages)
        current = [compact(p) for p in found if isinstance(p, dict)]
        return [], make_cursor(now, [p for p in current if p["status"] == "OPEN"])

    at, before = parse_cursor(cursor)
    since = at - int(overlap_minutes) * 60_000
    params = {"from": str(since), "pageSize": PAGE_SIZE, "sort": "+startTime"}
    if selector_text:
        params["problemSelector"] = selector_text
    found, _, more = client.pages(ctx, "problems", params, "problems", max_pages)
    seen = [compact(p) for p in found if isinstance(p, dict) and p.get("problemId")]
    known = set(before)

    events = []
    for problem in seen:
        if problem["status"] == "OPEN" and problem["problemId"] not in known:
            events.append(envelope(problem, "created", problem["startTime"]))
        elif problem["status"] == "CLOSED" and problem["problemId"] in known:
            events.append(envelope(problem, "closed", problem["endTime"] or problem["startTime"]))
    events.sort(key=lambda e: (e["version"] or "", e["subject"]["key"]))

    open_now = [p for p in seen if p["status"] == "OPEN"]
    if more:
        # The run was cut short: keep what the last poll knew, minus what closed.
        closed = {p["problemId"] for p in seen if p["status"] == "CLOSED"}
        seen_ids = {p["problemId"] for p in open_now}
        open_now += [{"problemId": i, "startTime": ""} for i in before if i not in closed and i not in seen_ids]
    return events, make_cursor(now, open_now)


def get_problem_event(ctx, ref):
    """The webhook's re-fetch: one problem as one envelope. A Custom integration notification is
    sent when a problem opens, when events merge into it and when it closes, and the payload does
    not say which, so the re-fetch emits `closed` for a closed problem and `updated` otherwise; the
    poll stays the source of `created`. `version` is the end time when closed, else
    `<start time>#<evidence count>`: later than the poll's `created` (the start time alone) and
    growing with every merge."""
    problem_id = text(ref, "ref", limit=256)
    doc = client.get(ctx, f"problems/{client.segment(problem_id)}", {"fields": "evidenceDetails"})
    payload = compact(doc)
    if not payload["problemId"]:
        raise RwError("internal", f"Dynatrace returned no problem for {problem_id}")
    if payload["status"] == "CLOSED":
        return [envelope(payload, "closed", payload["endTime"] or payload["startTime"])]
    details = doc.get("evidenceDetails") or {}
    count = details.get("totalCount") if isinstance(details.get("totalCount"), int) else len(details.get("details") or [])
    return [envelope(payload, "updated", f"{payload['startTime']}#{count:04d}")]
