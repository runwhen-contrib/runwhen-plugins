"""Pipeline executions: list (POST /pipeline/api/pipelines/execution/summary), get with the execution
graph (GET /pipeline/api/pipelines/execution/v2/{planExecutionId}), and the compact shapes tasks and
events return.

https://apidocs.harness.io/pipeline-execution-details
"""

import json

from . import client
from .errors import RwError
from .util import clamp, execution_id, identifier, identifiers, iso, seconds_between, split, tag_strings, text, to_millis

SUMMARY = "pipeline/api/pipelines/execution/summary"
DETAIL = "pipeline/api/pipelines/execution/v2/"
PAGE_SIZE = 100
# Harness' ExecutionStatus values (PascalCase, as the API returns and accepts them).
STATUSES = (
    "Running", "AsyncWaiting", "TaskWaiting", "TimedWaiting", "Failed", "Errored", "IgnoreFailed",
    "NotStarted", "Expired", "Aborted", "Discontinuing", "Queued", "Paused", "ResourceWaiting",
    "InterventionWaiting", "ApprovalWaiting", "WaitStepRunning", "QueuedLicenseLimitReached",
    "QueuedExecutionConcurrencyReached", "Success", "Suspended", "Skipped", "Pausing", "ApprovalRejected",
    "InputWaiting", "AbortedByFreeze",
)
# An execution in one of these has ended (Harness' final statuses).
FINAL = frozenset(
    ("Success", "Failed", "Errored", "IgnoreFailed", "Expired", "Aborted", "AbortedByFreeze",
     "ApprovalRejected", "Suspended", "Skipped")
)
# What execution.failed reports: the run broke. Aborted (a person stopped it) and AbortedByFreeze are
# not failures here; execution.completed reports them with their status.
FAILED = frozenset(("Failed", "Errored", "Expired", "ApprovalRejected"))
_BY_LOWER = {s.lower(): s for s in STATUSES}
# Graph nodes that structure an execution rather than do work.
_STRUCTURE = {"NG_EXECUTION", "NG_FORK", "NG_SECTION", "NG_SECTION_WITH_ROLLBACK_INFO", "NG_STAGES_STEP",
              "STAGES_STEP", "PIPELINE_SECTION", "ROLLBACK_OPTIONAL_CHILD_CHAIN", "ROLLBACK_SECTION",
              "STEP_GROUP", "NG_SPEC_STEP", "IDENTITY_STEP", "STRATEGY"}
MAX_STEPS = 200
MAX_PARAMS_CHARS = 2000


def statuses(value):
    """Harness statuses from a comma-separated input, case-insensitive (`failed` -> Failed)."""
    out = []
    for item in split(value):
        found = _BY_LOWER.get(item.replace("_", "").replace(" ", "").lower())
        if not found:
            raise RwError("invalid_input", f"status {item!r} is not a Harness execution status: {', '.join(STATUSES)}")
        if found not in out:
            out.append(found)
    return out


def _failure(container):
    for key in ("executionErrorInfo", "failureInfo", "failureInfoDTO"):
        info = container.get(key)
        if isinstance(info, dict) and str(info.get("message") or "").strip():
            return str(info["message"]).strip()
    return None


def _stages(summary):
    """The layout's stages in start order: identifier, name, type, status, times, failure message."""
    rows = []
    for node in (summary.get("layoutNodeMap") or {}).values():
        if not isinstance(node, dict) or str(node.get("nodeType") or "").lower() == "parallel":
            continue
        if node.get("nodeGroup") not in (None, "STAGE"):
            continue
        rows.append({
            "identifier": node.get("nodeIdentifier") or "",
            "name": node.get("name") or "",
            "type": node.get("nodeType") or "",
            "status": node.get("status") or "",
            "startTime": iso(node.get("startTs")),
            "endTime": iso(node.get("endTs")),
            "failureMessage": _failure(node),
        })
    rows.sort(key=lambda r: (r["startTime"] is None, r["startTime"] or "", r["identifier"]))
    return rows


def compact(summary):
    """A PipelineExecutionSummary as tasks and events return it: what an engineer looks at, flat."""
    trigger = summary.get("executionTriggerInfo") if isinstance(summary.get("executionTriggerInfo"), dict) else {}
    by = trigger.get("triggeredBy") if isinstance(trigger.get("triggeredBy"), dict) else {}
    extra = by.get("extraInfo") if isinstance(by.get("extraInfo"), dict) else {}
    cd = ((summary.get("moduleInfo") or {}).get("cd")) or {}
    start, end = summary.get("startTs"), summary.get("endTs")
    status = summary.get("status") or ""
    return {
        "planExecutionId": summary.get("planExecutionId") or "",
        "runSequence": summary.get("runSequence") if isinstance(summary.get("runSequence"), int) else None,
        "pipelineIdentifier": summary.get("pipelineIdentifier") or "",
        "name": summary.get("name") or summary.get("pipelineIdentifier") or "",
        "orgIdentifier": summary.get("orgIdentifier") or "",
        "projectIdentifier": summary.get("projectIdentifier") or "",
        "status": status,
        "ended": status in FINAL and end is not None,
        "startTime": iso(start),
        "endTime": iso(end),
        "durationSeconds": seconds_between(start, end),
        "triggerType": trigger.get("triggerType") or "",
        "triggeredBy": by.get("identifier") or by.get("triggerIdentifier") or "",
        "triggeredByEmail": extra.get("email") or "",
        "modules": [m for m in summary.get("modules") or [] if isinstance(m, str)],
        "environments": [e for e in cd.get("envIdentifiers") or [] if isinstance(e, str)],
        "services": [s for s in cd.get("serviceIdentifiers") or [] if isinstance(s, str)],
        "infrastructures": [i for i in cd.get("infrastructureIdentifiers") or [] if isinstance(i, str)],
        "tags": tag_strings(summary.get("tags")),
        "failureMessage": _failure(summary),
        "stages": _stages(summary),
    }


def body(pipelines=(), statuses_=(), start_ms=None, end_ms=None):
    """The PipelineExecution filter body."""
    out = {"filterType": "PipelineExecution"}
    if pipelines:
        out["pipelineIdentifiers"] = list(pipelines)
    if statuses_:
        out["status"] = list(statuses_)
    if start_ms is not None or end_ms is not None:
        out["timeRange"] = {k: v for k, v in (("startTime", start_ms), ("endTime", end_ms)) if v is not None}
    return out


def page(ctx, project, filter_body, number, size, search=""):
    """One page of executions in a project, newest start first: (summaries, total, last)."""
    params = {"projectIdentifier": project, "page": number, "size": size, "sort": "startTs,DESC"}
    if search:
        params["searchTerm"] = search
    data = client.call(ctx, "POST", SUMMARY, params, body=filter_body)
    data = data if isinstance(data, dict) else {}
    rows = [s for s in data.get("content") or [] if isinstance(s, dict)]
    total = data.get("totalElements") if isinstance(data.get("totalElements"), int) else len(rows)
    last = data.get("last") if isinstance(data.get("last"), bool) else (number + 1) * size >= total
    return rows, total, last


def read(ctx, project, filter_body, max_items, search=""):
    """Up to max_items executions of a project (pages of 100): (summaries, total, more)."""
    rows, total, number = [], 0, 0
    size = min(PAGE_SIZE, max(1, max_items))
    while True:
        batch, total, last = page(ctx, project, filter_body, number, size, search)
        rows.extend(batch)
        if last or not batch or len(rows) >= max_items:
            return rows[:max_items], total, not last or len(rows) > max_items
        number += 1


def list_executions(ctx, scope, pipeline, status, since, until, search, limit):
    """Executions across the scope's projects, newest first, at most `limit`."""
    limit = clamp(limit, 1, 100, "limit")
    now_ms = int(ctx.now().timestamp() * 1000)
    start_ms = to_millis(since, "since", now_ms)
    end_ms = to_millis(until, "until", now_ms)
    pipelines = identifiers(pipeline, "pipeline")
    filter_body = body(pipelines, statuses(status), start_ms, end_ms)
    search = text(search, "search", required=False, limit=128)
    rows, total = [], 0
    for project in scope.identifiers:
        batch, count, _ = page(ctx, project, filter_body, 0, limit, search)
        rows.extend(compact(s) for s in batch)
        total += count
    rows.sort(key=lambda r: (r["startTime"] or "", r["planExecutionId"]), reverse=True)
    items = rows[:limit]
    return {"projects": scope.identifiers, "total": total, "omitted": max(total - len(items), 0), "items": items}


def _params(node):
    params = node.get("stepParameters") if isinstance(node.get("stepParameters"), dict) else {}
    shown = json.dumps(params, separators=(",", ":"), sort_keys=True, default=str)
    if len(shown) <= MAX_PARAMS_CHARS:
        return params, False
    return {"_truncated": shown[:MAX_PARAMS_CHARS]}, True


def _stage_of(fqn):
    parts = str(fqn or "").split(".")
    return parts[2] if len(parts) > 2 and parts[0] == "pipeline" and parts[1] == "stages" else ""


def _order(graph):
    """Node ids in execution order: depth-first from the root, children before next."""
    adjacency = graph.get("nodeAdjacencyListMap") or {}
    order, seen = [], set()
    stack = [graph.get("rootNodeId")] if graph.get("rootNodeId") else []
    while stack:
        node = stack.pop()
        if not node or node in seen:
            continue
        seen.add(node)
        order.append(node)
        links = adjacency.get(node) or {}
        # push next first so children (deeper) come out before the next sibling chain
        stack.extend(reversed(list(links.get("nextIds") or [])))
        stack.extend(reversed(list(links.get("children") or [])))
    order.extend(n for n in (graph.get("nodeMap") or {}) if n not in seen)
    return order


def steps(graph):
    """The graph's step nodes in execution order: name, identifier, stage, type, status, times,
    parameters (the step's inputs, as run) and failure message."""
    nodes = graph.get("nodeMap") or {}
    out = []
    for node_id in _order(graph):
        node = nodes.get(node_id)
        if not isinstance(node, dict):
            continue
        step_type = str(node.get("stepType") or "")
        fqn = str(node.get("baseFqn") or "").split(".")
        is_stage = len(fqn) == 3 and fqn[:2] == ["pipeline", "stages"]
        if is_stage or step_type in _STRUCTURE or step_type.endswith("_STAGE") or step_type.endswith("STAGE_STEP"):
            continue
        params, cut = _params(node)
        out.append({
            "name": node.get("name") or "",
            "identifier": node.get("identifier") or "",
            "stage": _stage_of(node.get("baseFqn")),
            "stepType": step_type,
            "status": node.get("status") or "",
            "startTime": iso(node.get("startTs")),
            "endTime": iso(node.get("endTs")),
            "durationSeconds": seconds_between(node.get("startTs"), node.get("endTs")),
            "parameters": params,
            "parametersTruncated": cut,
            "failureMessage": _failure(node),
        })
    return out


def get_summary(ctx, project, plan_execution_id, graph=False):
    """The raw execution detail `data` ({pipelineExecutionSummary, executionGraph})."""
    params = {"projectIdentifier": project}
    if graph:
        params["renderFullBottomGraph"] = "true"
    data = client.call(ctx, "GET", DETAIL + client.segment(plan_execution_id), params)
    if not isinstance(data, dict) or not isinstance(data.get("pipelineExecutionSummary"), dict):
        raise RwError("internal", f"Harness returned no execution summary for {plan_execution_id}")
    return data


def get_execution(ctx, project, plan_execution_id):
    project = identifier(project, "project")
    plan_execution_id = execution_id(plan_execution_id)
    data = get_summary(ctx, project, plan_execution_id, graph=True)
    out = compact(data["pipelineExecutionSummary"])
    all_steps = steps(data.get("executionGraph") or {})
    out["steps"] = all_steps[:MAX_STEPS]
    out["stepsOmitted"] = max(len(all_steps) - MAX_STEPS, 0)
    out["failedSteps"] = [s["identifier"] for s in all_steps if s["status"] in FAILED or s["failureMessage"]]
    return out
