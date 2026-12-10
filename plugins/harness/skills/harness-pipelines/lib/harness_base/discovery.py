"""discover: the organization's projects and their pipelines, as an rw.discovery.v1 sync.

A resource is named by the Harness identifier (`LCPRODUS`, `Stage_2_Deployment_on_Live_Color`), which
fits one path segment and never changes; the display name is the item's displayName. The connection
(one organization of one account) is the root (D160): project has no parent, pipeline's parent is
project. Executions are not discovered: they grow with every run (events and the executions skill
cover them).
"""

import time

from . import pipelines as pl
from .errors import RwError
from .projects import resolve
from .util import tag_labels

PLATFORM = "harness"
SOURCE = "harness/discover"
BATCH = 500


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError(
            "invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}"
        )
    return str(resource["path"])


def project_document(project):
    return {
        "identifier": project["identifier"],
        "name": project["name"],
        "orgIdentifier": project["orgIdentifier"],
        "description": project["description"],
        "modules": project["modules"],
        "tags": project["tags"],
        "color": project["color"],
    }


def pipeline_document(pipeline):
    return {k: v for k, v in pipeline.items() if k != "rawTags"}


def summarize(counts, partitions, errors, duration_ms):
    totals = {"complete": 0, "failed": 0, "forbidden": 0, "excluded": 0}
    for p in partitions:
        totals[p["status"]] += 1
    summary = {"counts": dict(counts), "partitions": totals, "durationMs": duration_ms}
    if errors:
        summary["errors"] = list(errors)
    return summary


def _fail(ctx, errors, code, message, scope):
    errors.append({"code": code, "message": message[:4096], "scope": scope})
    ctx.error(code, message, scope=scope)


def discover(ctx, configured_projects, max_pipelines):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    items, partitions, errors, listing = [], [], [], []
    counts = {"project": 0, "pipeline": 0}

    scope = resolve(ctx, configured_projects)
    project_partition = {"type": "project", "parentPath": path, "count": len(scope.projects)}
    if scope.source == "none":
        project_partition.update(status="forbidden" if scope.listing == "forbidden" else "failed", reason=scope.note)
        _fail(ctx, errors, "permission_denied" if scope.listing == "forbidden" else "not_found", scope.note, "project")
    elif not scope.complete:
        project_partition.update(status="failed", reason=scope.note)
        _fail(ctx, errors, "internal", scope.note, "project")
    else:
        project_partition["status"] = "complete"
        if scope.note:
            project_partition["reason"] = scope.note
    partitions.append(project_partition)

    for project in scope.projects:
        pid = project["identifier"]
        item = {
            "identity": {"platform": PLATFORM, "chain": [{"type": "project", "name": pid}]},
            "displayName": (project["name"] or pid)[:255],
            "document": project_document(project),
        }
        labels = tag_labels(project.get("rawTags"))
        if labels:
            item["labels"] = labels
        items.append(item)
        counts["project"] += 1
        listing.append({"type": "project", "project": pid, "identifier": pid, "name": project["name"]})

        parent = f"{path}/projects/{pid}"
        try:
            found, total, more = pl.read(ctx, pid, max_pipelines)
        except RwError as exc:
            status = (exc.details or {}).get("status")
            reason = f"listing the pipelines of project {pid} failed: {exc}"
            if status == 403:
                partitions.append({"type": "pipeline", "parentPath": parent, "status": "forbidden", "count": 0, "reason": reason})
                _fail(ctx, errors, "permission_denied", reason, f"pipeline:{pid}")
                continue
            if exc.code in ("unreachable", "timeout", "rate_limited", "not_found", "internal"):
                partitions.append({"type": "pipeline", "parentPath": parent, "status": "failed", "count": 0, "reason": reason})
                _fail(ctx, errors, exc.code, reason, f"pipeline:{pid}")
                continue
            raise
        partition = {"type": "pipeline", "parentPath": parent, "count": len(found)}
        if more:
            reason = (f"project {pid} has {total} pipelines and maxPipelines is {max_pipelines}: the partition "
                      "is not complete, so nothing is swept; raise maxPipelines")
            partition.update(status="failed", reason=reason)
            _fail(ctx, errors, "internal", reason, f"pipeline:{pid}")
        else:
            partition["status"] = "complete"
        partitions.append(partition)
        for pipeline in found:
            entry = {
                "identity": {
                    "platform": PLATFORM,
                    "chain": [{"type": "project", "name": pid}, {"type": "pipeline", "name": pipeline["identifier"]}],
                },
                "displayName": (pipeline["name"] or pipeline["identifier"])[:255],
                "document": pipeline_document(pipeline),
            }
            labels = tag_labels(pipeline.get("rawTags"))
            if labels:
                entry["labels"] = labels
            items.append(entry)
            counts["pipeline"] += 1
            listing.append({"type": "pipeline", "project": pid, "identifier": pipeline["identifier"], "name": pipeline["name"]})

    summary = summarize(counts, partitions, errors, int((time.monotonic() - started) * 1000))
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {
        "summary": summary,
        "resources": {
            "projectsFrom": scope.source,
            "total": len(listing),
            "items": listing[:200],
            "omitted": max(len(listing) - 200, 0),
        },
    }
    return outputs, sync
