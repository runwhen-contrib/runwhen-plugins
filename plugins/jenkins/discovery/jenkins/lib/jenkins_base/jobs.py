"""Jobs and folders: list-jobs (status of every job in a folder tree) and get-job (one item in full).

https://www.jenkins.io/doc/book/using/remote-access-api/
"""

from . import client, names
from .errors import RwError
from .util import SECRET_VALUE, build_brief, clamp, iso, kind_of, status_of, text
from .walk import walk

LIST_FIELDS = (
    "name,fullName,fullDisplayName,url,color,buildable,disabled,healthReport[score],"
    "lastBuild[number,result,timestamp,duration,building],"
    "lastCompletedBuild[number,result,timestamp,duration],"
    "lastSuccessfulBuild[number,timestamp],lastFailedBuild[number,timestamp]"
)
STATUS_FILTERS = ("passing", "failing", "unstable", "aborted", "never-built", "disabled", "building", "broken")
BUILD = "number,result,timestamp,duration,building"
GET_FIELDS = (
    "name,fullName,fullDisplayName,displayName,description,url,buildable,disabled,color,inQueue,"
    "concurrentBuild,labelExpression,nextBuildNumber,healthReport[score,description],"
    f"lastBuild[{BUILD}],lastCompletedBuild[{BUILD}],lastSuccessfulBuild[{BUILD}],"
    f"lastFailedBuild[{BUILD}],lastStableBuild[number],lastUnsuccessfulBuild[{BUILD}],"
    "upstreamProjects[fullName],downstreamProjects[fullName],"
    "property[parameterDefinitions[name,type,description,choices,defaultParameterValue[value]]],"
    f"builds[{BUILD}]{{0,10}},"
    "jobs[name,fullName,color]"
)


def target_item(ctx, value, what, types):
    """The item a task is about: its input, else the run's target when it is a discovered resource
    of one of `types` (jenkins/job, jenkins/folder). (full name, build ref or None)."""
    if str(value or "").strip():
        return names.parse_item(value, what)
    resource = ctx.resource or {}
    kind = str(resource.get("type") or "")
    if kind in {f"jenkins/{t}" for t in types} and resource.get("name"):
        return names.parse_item(resource["name"], what)
    return None, None


def _health(item):
    scores = [r["score"] for r in item.get("healthReport") or [] if isinstance(r, dict) and isinstance(r.get("score"), int)]
    return min(scores) if scores else None


def _since(build):
    if not isinstance(build, dict) or not isinstance(build.get("number"), int):
        return None
    return {"number": build["number"], "startedAt": iso(build.get("timestamp"))}


def row(item):
    status, building = status_of(item)
    return {
        "fullName": item["fullName"],
        "displayName": str(item.get("fullDisplayName") or item["fullName"]),
        "kind": kind_of(item),
        "status": status,
        "building": building,
        "url": str(item.get("url") or ""),
        "lastBuild": build_brief(item.get("lastBuild")),
        "lastCompletedBuild": build_brief(item.get("lastCompletedBuild")),
        "lastSuccess": _since(item.get("lastSuccessfulBuild")),
        "lastFailure": _since(item.get("lastFailedBuild")),
        "healthScore": _health(item),
    }


def _matches(item_row, status):
    if not status:
        return True
    if status == "building":
        return item_row["building"]
    if status == "broken":
        return item_row["status"] in ("failing", "unstable")
    return item_row["status"] == status


def list_jobs(ctx, folder, status, text_query, limit, max_items):
    """Every job under a folder (default: the whole controller, or the target folder), with its
    status and last builds; filtered by status and name text, sorted by full name."""
    root, _ = target_item(ctx, folder, "folder", ("folder",))
    root = root or ""
    status = text(status, "status", required=False, limit=32).lower()
    if status and status not in STATUS_FILTERS:
        raise RwError("invalid_input", f"status must be one of {', '.join(STATUS_FILTERS)} or empty; got {status!r}")
    query = text(text_query, "text", required=False, limit=200).lower()
    limit = clamp(limit, 1, 1000, "limit")
    result = walk(ctx, [root], LIST_FIELDS, max_items)
    jobs = [row(i) for i in result.items if "children" not in i]
    folders = sum(1 for i in result.items if "children" in i)
    matched = [r for r in jobs if _matches(r, status) and (not query or query in r["fullName"].lower())]
    matched.sort(key=lambda r: r["fullName"].lower())
    for reason in result.reasons:
        ctx.error("internal", reason, scope="walk")
    return {
        "folder": root,
        "folders": folders,
        "jobsSeen": len(jobs),
        "complete": result.complete,
        "total": len(matched),
        "omitted": max(len(matched) - limit, 0),
        "items": matched[:limit],
    }


def _parameter_definitions(item):
    out = []
    for prop in item.get("property") or []:
        if not isinstance(prop, dict):
            continue
        for definition in prop.get("parameterDefinitions") or []:
            if not isinstance(definition, dict) or not definition.get("name"):
                continue
            kind = str(definition.get("type") or "")
            default = (definition.get("defaultParameterValue") or {}).get("value") if isinstance(
                definition.get("defaultParameterValue"), dict
            ) else None
            if "Password" in kind or "Secret" in kind:
                default = SECRET_VALUE if default is not None else None
            row_ = {"name": str(definition["name"]), "type": kind, "description": definition.get("description") or ""}
            if default is not None:
                row_["default"] = default if isinstance(default, (str, int, float, bool)) else str(default)
            if isinstance(definition.get("choices"), list):
                row_["choices"] = [str(c) for c in definition["choices"]][:50]
            out.append(row_)
    return out


def get_job(ctx, job):
    """One job (or folder) in full: status, health, permalinks, the last ten builds, parameters,
    upstream and downstream jobs; a folder lists its items instead."""
    full_name, _ = target_item(ctx, job, "job", ("job", "folder"))
    if not full_name:
        raise RwError("invalid_input", "job is required: a full name such as Folder/My job, or a job URL")
    try:
        doc = client.get_json(ctx, names.item_path(full_name) + "/api/json", {"tree": GET_FIELDS})
    except RwError as exc:
        if exc.code == "not_found":
            raise RwError(
                "not_found",
                f"no job or folder {full_name!r} that this connection can see (Jenkins answers 404 for "
                "an item the user may not read); list-jobs shows the full names",
            ) from None
        raise
    doc["fullName"] = doc.get("fullName") or full_name
    out = {
        "fullName": doc["fullName"],
        "displayName": str(doc.get("fullDisplayName") or doc.get("displayName") or doc["fullName"]),
        "kind": kind_of(doc),
        "class": str(doc.get("_class") or ""),
        "url": str(doc.get("url") or ""),
        "description": doc.get("description") or "",
        "health": [
            {"score": r["score"], "description": str(r.get("description") or "")}
            for r in doc.get("healthReport") or []
            if isinstance(r, dict) and isinstance(r.get("score"), int)
        ],
    }
    if isinstance(doc.get("jobs"), list):
        children = []
        for child in doc["jobs"]:
            if not isinstance(child, dict) or not child.get("name"):
                continue
            child_full = child.get("fullName") or f"{doc['fullName']}/{child['name']}"
            entry = {"fullName": child_full, "kind": kind_of(child)}
            if "color" in child:
                entry["status"] = status_of(child)[0]
            children.append(entry)
        out["items"] = children
        return out
    status, building = status_of(doc)
    out.update(
        {
            "status": status,
            "building": building,
            "buildable": bool(doc.get("buildable", True)),
            "disabled": bool(doc.get("disabled", False)),
            "inQueue": bool(doc.get("inQueue", False)),
            "concurrentBuild": bool(doc.get("concurrentBuild", False)),
            "labelExpression": doc.get("labelExpression"),
            "nextBuildNumber": doc.get("nextBuildNumber"),
            "lastBuild": build_brief(doc.get("lastBuild")),
            "lastCompletedBuild": build_brief(doc.get("lastCompletedBuild")),
            "lastSuccessfulBuild": build_brief(doc.get("lastSuccessfulBuild")),
            "lastFailedBuild": build_brief(doc.get("lastFailedBuild")),
            "lastUnsuccessfulBuild": build_brief(doc.get("lastUnsuccessfulBuild")),
            "lastStableBuildNumber": (doc.get("lastStableBuild") or {}).get("number"),
            "recentBuilds": [b for b in (build_brief(x) for x in doc.get("builds") or []) if b],
            "parameters": _parameter_definitions(doc),
            "upstream": [p["fullName"] for p in doc.get("upstreamProjects") or [] if isinstance(p, dict) and p.get("fullName")],
            "downstream": [p["fullName"] for p in doc.get("downstreamProjects") or [] if isinstance(p, dict) and p.get("fullName")],
        }
    )
    return out
