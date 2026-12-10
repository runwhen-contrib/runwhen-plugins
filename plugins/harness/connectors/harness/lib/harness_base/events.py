"""execution.failed and execution.completed: polls of the execution summary, and the re-fetch behind
Harness' pipeline notification webhook.

An execution has no "updated since" query, but it starts once and ends once, and the summary list
filters on start time. So a poll reads, per project, the executions that started since the previous
poll's window (or earlier, for those it last saw still running) and reports each one that ended since
the previous poll: `created` (an execution's end is the only event about it), version its end time.
The cursor carries the poll time, the time of the first poll (nothing that ended before it is
reported, so a new subscription starts from the present) and the executions seen still running.
"""

import json

from . import executions as ex
from .errors import RwError
from .projects import resolve
from .util import execution_id, identifier, identifiers, millis, text

CURSOR_VERSION = 1
MAX_RUNNING = 500
MAX_EVENTS = 500
CONDITIONS = {
    "failed": lambda s: s in ex.FAILED,
    "completed": lambda s: s in ex.FINAL,
}


def envelope(execution, condition):
    """An rw.events.v1 envelope. `self` is false: this plugin never starts or changes an execution."""
    run = f" #{execution['runSequence']}" if execution.get("runSequence") is not None else ""
    match = {
        "project": execution["projectIdentifier"],
        "pipeline": execution["pipelineIdentifier"],
        "status": execution["status"],
        "module": execution["modules"],
        "environment": execution["environments"],
    }
    return {
        "subject": {
            "type": "execution",
            "key": execution["planExecutionId"],
            "external_id": f"{execution['pipelineIdentifier']}{run}"[:255],
            "title": f"{execution['name']}{run} {execution['status']} ({execution['projectIdentifier']})"[:512],
            "state": execution["status"],
        },
        "kind": "created",
        "self": False,
        "version": execution["endTime"] or execution["startTime"] or "",
        "match": match,
        "payload": execution,
    }


def parse_cursor(cursor):
    """(poll time ms, first poll time ms, {planExecutionId: [project, start ms]})."""
    try:
        state = json.loads(cursor)
        at, since = int(state["at"]), int(state["from"])
        running = state.get("running") or {}
        if state.get("v") != CURSOR_VERSION or at <= 0 or since <= 0 or not isinstance(running, dict):
            raise ValueError
        running = {str(k): [str(v[0]), int(v[1])] for k, v in running.items()}
    except (ValueError, TypeError, KeyError, IndexError):
        raise RwError("invalid_input", "cursor is not a Harness execution cursor") from None
    return at, since, running


def make_cursor(at_ms, since_ms, running):
    """The next cursor; the running set keeps the newest MAX_RUNNING executions."""
    newest = sorted(running.items(), key=lambda kv: (kv[1][1], kv[0]), reverse=True)[:MAX_RUNNING]
    return json.dumps({"v": CURSOR_VERSION, "at": at_ms, "from": since_ms, "running": dict(newest)},
                      separators=(",", ":"), sort_keys=True)


def projects_to_poll(ctx, configured, filter_):
    """The projects a poll reads: the subscriptions' project values when they all name projects,
    else the `projects` setting or the organization's projects."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    wanted = [p for p in identifiers(filter_.get("project") or [], "filter.project")]
    narrowed = identifiers(configured, "projects")
    if wanted:
        return [p for p in wanted if not narrowed or p in narrowed]
    scope = resolve(ctx, configured)
    if scope.source == "none":
        raise RwError("permission_denied" if scope.listing == "forbidden" else "not_found",
                      f"no project to poll: {scope.note}")
    return scope.identifiers


def poll(ctx, condition, cursor, filter_, configured, overlap_minutes, lookback_hours, max_pages):
    """(events oldest first, next cursor)."""
    if condition not in CONDITIONS:
        raise RwError("internal", f"unknown condition {condition!r}")
    wants = CONDITIONS[condition]
    now = millis(ctx.now())
    filter_ = filter_ if isinstance(filter_, dict) else {}
    pipelines = identifiers(filter_.get("pipeline") or [], "filter.pipeline")
    projects = projects_to_poll(ctx, configured, filter_)
    max_items = max(1, int(max_pages)) * ex.PAGE_SIZE

    if not cursor:
        since = now
        window = now - int(lookback_hours) * 3_600_000
        before, prev_at = {}, now
    else:
        prev_at, since, before = parse_cursor(text(cursor, "cursor", limit=65536))
        window = prev_at - int(overlap_minutes) * 60_000
        starts = [start for project, start in before.values() if project in projects]
        if starts:
            window = min(window, min(starts))
        window = max(window, now - int(lookback_hours) * 3_600_000)
    floor = max(prev_at - int(overlap_minutes) * 60_000, since)

    events, running, cut = [], {}, False
    for project in projects:
        rows, total, more = ex.read(ctx, project, ex.body(pipelines, (), window, None), max_items)
        if more:
            cut = True
            ctx.error("internal", f"project {project}: {total} executions started since the window; read "
                      f"{len(rows)} (maxPages); the next poll reads this window again", scope=project)
        for summary in rows:
            execution = ex.compact(summary)
            eid = execution["planExecutionId"]
            if not eid:
                continue
            if not execution["ended"]:
                start = summary.get("startTs") if isinstance(summary.get("startTs"), int) else now
                running[eid] = [project, start]
                continue
            end = summary.get("endTs")
            if cursor and isinstance(end, int) and end >= floor and wants(execution["status"]):
                events.append(envelope(execution, condition))
    # Executions the last poll saw running in projects this poll did not reach stay remembered.
    for eid, (project, start) in before.items():
        if project not in projects and eid not in running:
            running[eid] = [project, start]
    events.sort(key=lambda e: (e["version"], e["subject"]["key"]))
    events = events[:MAX_EVENTS]
    next_at = prev_at if cut and cursor else now
    if cut and cursor:
        for eid, value in before.items():
            running.setdefault(eid, value)
    return events, make_cursor(next_at, since, running)


def from_webhook(ctx, condition, body):
    """The webhook's re-fetch: a pipeline notification body ({"eventData": {planExecutionId,
    projectIdentifier, ...}}) names the execution; this reads its summary and returns one envelope
    when it has ended in a status the condition reports, else none (a notification for a start, or
    one that raced the end)."""
    if condition not in CONDITIONS:
        raise RwError("internal", f"unknown condition {condition!r}")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            raise RwError("invalid_input", "the notification body is not JSON") from None
    if not isinstance(body, dict):
        raise RwError("invalid_input", "the notification body is not a JSON object")
    data = body.get("eventData") if isinstance(body.get("eventData"), dict) else body
    eid = data.get("planExecutionId")
    project = data.get("projectIdentifier")
    if not eid or not project:
        raise RwError("invalid_input", "the notification names no planExecutionId and projectIdentifier (eventData)")
    detail = ex.get_summary(ctx, identifier(project, "projectIdentifier"), execution_id(eid))
    execution = ex.compact(detail["pipelineExecutionSummary"])
    if not execution["ended"] or not CONDITIONS[condition](execution["status"]):
        return []
    return [envelope(execution, condition)]
