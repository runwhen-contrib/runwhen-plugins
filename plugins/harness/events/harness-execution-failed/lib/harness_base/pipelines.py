"""Pipelines: list (POST /pipeline/api/pipelines/list) and get one with its YAML
(GET /pipeline/api/pipelines/{pipelineIdentifier}).

https://apidocs.harness.io/pipeline/getpipelinelist
https://apidocs.harness.io/pipeline/getpipeline
"""

from . import client
from .util import clamp, identifier, iso, tag_strings, text

LIST = "pipeline/api/pipelines/list"
PAGE_SIZE = 100
MAX_YAML = 60_000


def compact(item, project):
    """A PMSPipelineSummaryResponse as tasks and discovery return it."""
    summary = item.get("executionSummaryInfo") if isinstance(item.get("executionSummaryInfo"), dict) else {}
    deployments = [n for n in summary.get("deployments") or [] if isinstance(n, int)]
    errors = [n for n in summary.get("numOfErrors") or [] if isinstance(n, int)]
    last_id = summary.get("lastExecutionId")
    return {
        "identifier": item.get("identifier") or "",
        "name": item.get("name") or item.get("identifier") or "",
        "projectIdentifier": project,
        "description": item.get("description") or "",
        "modules": [m for m in item.get("modules") or [] if isinstance(m, str)],
        "stageNames": [s for s in item.get("stageNames") or [] if isinstance(s, str)],
        "numOfStages": item.get("numOfStages") if isinstance(item.get("numOfStages"), int) else None,
        "storeType": item.get("storeType") or "",
        "tags": tag_strings(item.get("tags")),
        "rawTags": item.get("tags") if isinstance(item.get("tags"), dict) else {},
        "lastExecution": (
            {
                "planExecutionId": last_id,
                "status": summary.get("lastExecutionStatus") or "",
                "startTime": iso(summary.get("lastExecutionTs")),
            }
            if last_id
            else None
        ),
        # Harness' executionSummaryInfo covers the last 7 days, one count per day.
        "last7Days": {"executions": sum(deployments), "failed": sum(errors)},
    }


def page(ctx, project, number, size, search=""):
    params = {"projectIdentifier": project, "page": number, "size": size}
    if search:
        params["searchTerm"] = search
    data = client.call(ctx, "POST", LIST, params, body={"filterType": "PipelineSetup"})
    data = data if isinstance(data, dict) else {}
    rows = [p for p in data.get("content") or [] if isinstance(p, dict) and p.get("identifier")]
    total = data.get("totalElements") if isinstance(data.get("totalElements"), int) else len(rows)
    last = data.get("last") if isinstance(data.get("last"), bool) else (number + 1) * size >= total
    return rows, total, last


def read(ctx, project, max_items, search=""):
    """Up to max_items pipelines of a project: (compact pipelines, total, more)."""
    rows, total, number = [], 0, 0
    size = min(PAGE_SIZE, max(1, max_items))
    while True:
        batch, total, last = page(ctx, project, number, size, search)
        rows.extend(compact(p, project) for p in batch)
        if last or not batch or len(rows) >= max_items:
            return rows[:max_items], total, not last or len(rows) > max_items
        number += 1


def list_pipelines(ctx, scope, search, limit):
    limit = clamp(limit, 1, 500, "limit")
    search = text(search, "search", required=False, limit=128)
    items, total = [], 0
    for project in scope.identifiers:
        rows, count, _ = read(ctx, project, limit, search)
        items.extend(rows)
        total += count
    for item in items:
        item.pop("rawTags", None)
    items.sort(key=lambda p: (p["projectIdentifier"], p["identifier"]))
    shown = items[:limit]
    return {"projects": scope.identifiers, "total": total, "omitted": max(total - len(shown), 0), "items": shown}


def get_pipeline(ctx, project, pipeline):
    project = identifier(project, "project")
    pipeline = identifier(pipeline, "pipeline")
    data = client.call(ctx, "GET", "pipeline/api/pipelines/" + client.segment(pipeline), {"projectIdentifier": project})
    data = data if isinstance(data, dict) else {}
    yaml_text = data.get("yamlPipeline") or ""
    validity = data.get("entityValidityDetails") if isinstance(data.get("entityValidityDetails"), dict) else {}
    git = data.get("gitDetails") if isinstance(data.get("gitDetails"), dict) else {}
    return {
        "identifier": pipeline,
        "projectIdentifier": project,
        "modules": [m for m in data.get("modules") or [] if isinstance(m, str)],
        "storeType": data.get("storeType") or "",
        "valid": validity.get("valid") if isinstance(validity.get("valid"), bool) else None,
        "gitDetails": {k: git.get(k) for k in ("repoName", "branch", "filePath") if git.get(k)},
        "yaml": yaml_text[:MAX_YAML],
        "yamlTruncated": len(yaml_text) > MAX_YAML,
    }
