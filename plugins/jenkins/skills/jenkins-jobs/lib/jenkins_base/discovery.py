"""discover: the controller's folders and jobs, as an rw.discovery.v1 sync.

Both types sit directly under the connection: Jenkins nests folders to any depth, and a type has one
fixed parent, so the folder a job sits in is a `folder` resource with an `owns` edge to it instead.
A resource is named by the item's full name as one path segment (names.resource_name:
`Deployment%2FPre-Deployment%20Checks`); its display name is Jenkins' fullDisplayName
(`Deployment » Pre-Deployment Checks`).

The branch and pull-request jobs of a multibranch project come and go with branches; unless
`includeBranchJobs` is set, discovery keeps the multibranch project (a folder) and stops there.
"""

import time

from . import names
from .errors import RwError
from .util import build_brief, kind_of, status_of, text
from .walk import walk

PLATFORM = "jenkins"
SOURCE = "jenkins/discover"
BATCH = 500
LISTED = 200
FIELDS = (
    "name,fullName,displayName,fullDisplayName,description,url,buildable,disabled,color,"
    "healthReport[score,description],"
    "lastBuild[number,result,timestamp,duration,building],"
    "lastCompletedBuild[number,result,timestamp,duration],"
    "upstreamProjects[fullName],downstreamProjects[fullName],"
    "property[parameterDefinitions[name,type]]"
)
MULTIBRANCH = ("multibranch",)


def connection_path(resource):
    resource = resource or {}
    if resource.get("type") != f"{PLATFORM}/connection" or not resource.get("path"):
        raise RwError("invalid_input", f"discover runs on a {PLATFORM}/connection, got {resource.get('type')!r}")
    return str(resource["path"])


def _health(item):
    reports = [r for r in item.get("healthReport") or [] if isinstance(r, dict) and isinstance(r.get("score"), int)]
    if not reports:
        return None
    worst = min(reports, key=lambda r: r["score"])
    return {"score": worst["score"], "description": str(worst.get("description") or "")}


def _related(item, key):
    return [
        names.resource_name(p["fullName"])
        for p in item.get(key) or []
        if isinstance(p, dict) and isinstance(p.get("fullName"), str) and p["fullName"]
    ]


def _parameters(item):
    out = []
    for prop in item.get("property") or []:
        if not isinstance(prop, dict):
            continue
        for definition in prop.get("parameterDefinitions") or []:
            if isinstance(definition, dict) and definition.get("name"):
                out.append({"name": str(definition["name"]), "type": str(definition.get("type") or "")})
    return out


def document(item):
    """The stored document of one folder or job (the facets project over it)."""
    full = item["fullName"]
    up = names.parent(full)
    doc = {
        "fullName": full,
        "displayName": str(item.get("fullDisplayName") or item.get("displayName") or full),
        "class": str(item.get("_class") or ""),
        "kind": kind_of(item),
        "description": item.get("description") or "",
        "url": str(item.get("url") or ""),
        "parent": names.resource_name(up) if up else None,
        "health": _health(item),
    }
    if "children" in item:
        doc["items"] = [names.resource_name(c) for c in item["children"]] if item.get("expanded", True) else []
        doc["itemCount"] = len(item["children"])
        return doc
    status, building = status_of(item)
    last = build_brief(item.get("lastBuild"))
    done = build_brief(item.get("lastCompletedBuild"))
    doc.update(
        {
            "buildable": bool(item.get("buildable", True)),
            "disabled": bool(item.get("disabled", False)),
            "color": str(item.get("color") or ""),
            "status": status,
            "building": building,
            "parameters": _parameters(item),
            "upstream": _related(item, "upstreamProjects"),
            "downstream": _related(item, "downstreamProjects"),
            "lastBuild": last,
            "lastCompletedBuild": done,
        }
    )
    return doc


def discover(ctx, root_folder, include_branch_jobs, max_items):
    """(outputs, sync document)."""
    started = time.monotonic()
    path = connection_path(ctx.resource)
    root = text(root_folder, "rootFolder", required=False, limit=1024).strip("/")
    if root:
        root = names.check_full_name(root, "rootFolder")

    def descend(folder):
        return include_branch_jobs or kind_of(folder) not in MULTIBRANCH

    result = walk(ctx, [root], FIELDS, max_items, descend)
    items, listing, counts = [], [], {"folder": 0, "job": 0}
    for item in result.items:
        kind = "folder" if "children" in item else "job"
        counts[kind] += 1
        doc = document(item)
        items.append(
            {
                "identity": {"platform": PLATFORM, "chain": [{"type": kind, "name": names.resource_name(item["fullName"])}]},
                "displayName": doc["displayName"][:255] or item["fullName"][:255],
                "document": doc,
            }
        )
        row = {"type": kind, "fullName": item["fullName"], "kind": doc["kind"]}
        if kind == "job":
            row["status"] = doc["status"]
        listing.append(row)

    errors, partitions = [], []
    for kind in ("folder", "job"):
        partition = {"type": kind, "parentPath": path, "status": "complete" if result.complete else "failed", "count": counts[kind]}
        if not result.complete:
            reason = "; ".join(result.reasons)[:4000] + (
                ": the walk is not complete, so nothing is swept; raise maxItems or set rootFolder"
            )
            partition["reason"] = reason
        partitions.append(partition)
    if not result.complete:
        message = "; ".join(result.reasons)[:1000]
        errors.append({"code": "internal", "message": message, "scope": "walk"})
        ctx.error("internal", message, scope="walk")

    summary = {
        "counts": counts,
        "partitions": {
            "complete": sum(1 for p in partitions if p["status"] == "complete"),
            "failed": sum(1 for p in partitions if p["status"] == "failed"),
            "forbidden": 0,
            "excluded": 0,
        },
        "durationMs": int((time.monotonic() - started) * 1000),
    }
    if errors:
        summary["errors"] = errors
    batches = [{"seq": i // BATCH + 1, "items": items[i : i + BATCH]} for i in range(0, len(items), BATCH)]
    sync = {
        "apiVersion": "rw.discovery.v1",
        "open": {"source": SOURCE, "scopePath": path, "mode": "full"},
        "batches": batches,
        "commit": {"partitions": partitions, "summary": summary},
    }
    outputs = {
        "summary": summary,
        "items": {
            "total": len(listing),
            "requests": result.requests,
            "items": listing[:LISTED],
            "omitted": max(len(listing) - LISTED, 0),
        },
    }
    return outputs, sync

