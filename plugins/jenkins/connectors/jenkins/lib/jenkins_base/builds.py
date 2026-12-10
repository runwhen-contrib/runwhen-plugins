"""Builds: list-builds, get-build, get-build-log (the console tail) and list-queue.

https://www.jenkins.io/doc/book/using/remote-access-api/
"""

import re

from . import client, names
from .errors import RwError
from .jobs import target_item
from .util import (
    RESULTS,
    build_brief,
    causes,
    clamp,
    iso,
    millis,
    parameters,
    test_summary,
    text,
)

CAUSES = "causes[shortDescription,userId,userName,upstreamProject,upstreamBuild,upstreamUrl]"
LIST_FIELDS = (
    "number,url,result,building,timestamp,duration,description,"
    f"actions[{CAUSES},parameters[name,value]]"
)
LIST_MAX = 100      # Job.getBuilds() as `builds` lists at most 100
CHANGE = "commitId,author[fullName],msg,timestamp"
GET_FIELDS = (
    "number,url,displayName,fullDisplayName,result,building,inProgress,timestamp,duration,"
    "estimatedDuration,description,builtOn,keepLog,queueId,"
    f"actions[{CAUSES},parameters[name,value],failCount,skipCount,totalCount],"
    "artifacts[fileName,relativePath],"
    f"changeSet[kind,items[{CHANGE}]],changeSets[kind,items[{CHANGE}]],"
    "culprits[fullName],executor[progress,likelyStuck],"
    "previousBuild[number],nextBuild[number]"
)
MAX_ARTIFACTS = 50
MAX_CHANGES = 20
LOG_HEADERS = ("x-text-size", "x-more-data")
MAX_MATCHES = 500


def _job(ctx, job):
    full_name, ref = target_item(ctx, job, "job", ("job",))
    if not full_name:
        raise RwError("invalid_input", "job is required: a full name such as Folder/My job, or a job or build URL")
    return full_name, ref


def _not_found(exc, message):
    """`message` as not_found when Jenkins answered 404; the error unchanged otherwise."""
    return RwError("not_found", message) if exc.code == "not_found" else exc


def _no_build(ref, full_name):
    return (
        f"no build {ref} of {full_name!r}: the build was discarded or has not run yet (a permalink such as "
        "lastFailedBuild has no build until one matches), or the job is not visible to this connection"
    )


def _summary(build):
    out = build_brief(build) or {"number": build.get("number")}
    out["url"] = str(build.get("url") or "")
    out["description"] = build.get("description")
    out["causes"] = causes(build)
    out["parameters"] = parameters(build)
    return out


def list_builds(ctx, job, result, limit):
    """The job's most recent builds, newest first (Jenkins lists at most 100): number, result,
    start, duration, description, causes and parameters."""
    full_name, _ = _job(ctx, job)
    limit = clamp(limit, 1, LIST_MAX, "limit")
    result = text(result, "result", required=False, limit=16).upper()
    if result and result not in RESULTS + ("BUILDING",):
        raise RwError("invalid_input", f"result must be one of {', '.join(RESULTS)}, BUILDING or empty; got {result!r}")
    count = LIST_MAX if result else limit
    try:
        doc = client.get_json(
            ctx, names.item_path(full_name) + "/api/json", {"tree": f"builds[{LIST_FIELDS}]{{0,{count}}},jobs[name]"}
        )
    except RwError as exc:
        raise _not_found(
            exc,
            f"no job {full_name!r} that this connection can see (Jenkins answers 404 for an item the user "
            "may not read); jenkins-jobs/list-jobs shows the full names",
        ) from None
    if isinstance(doc.get("jobs"), list):
        raise RwError("invalid_input", f"{full_name} is a folder, not a job; list-jobs lists what is in it")
    rows = [_summary(b) for b in doc.get("builds") or [] if isinstance(b, dict) and isinstance(b.get("number"), int)]
    if result == "BUILDING":
        rows = [r for r in rows if r.get("building")]
    elif result:
        rows = [r for r in rows if r.get("result") == result]
    return {"job": full_name, "total": len(rows), "omitted": max(len(rows) - limit, 0), "items": rows[:limit]}


def _changes(doc):
    out = []
    sets = list(doc.get("changeSets") or [])
    if isinstance(doc.get("changeSet"), dict):
        sets.append(doc["changeSet"])
    for change_set in sets:
        for item in (change_set or {}).get("items") or []:
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "commitId": str(item.get("commitId") or ""),
                    "author": str((item.get("author") or {}).get("fullName") or ""),
                    "message": str(item.get("msg") or "")[:500],
                    "timestamp": iso(item.get("timestamp")),
                }
            )
    return out


def get_build(ctx, job, build):
    """One build in full: result, times, causes, parameters, test counts, artifacts, changes,
    culprits, the agent it ran on and the builds around it."""
    full_name, from_url = _job(ctx, job)
    ref = names.build_ref(build if str(build or "").strip() else (from_url or ""))
    path = names.item_path(full_name) + f"/{ref}/api/json"
    try:
        doc = client.get_json(ctx, path, {"tree": GET_FIELDS})
    except RwError as exc:
        raise _not_found(exc, _no_build(ref, full_name)) from None
    building = bool(doc.get("building"))
    out = build_brief(doc) or {"number": doc.get("number")}
    changes = _changes(doc)
    artifacts = [
        {"fileName": str(a.get("fileName") or ""), "relativePath": str(a.get("relativePath") or "")}
        for a in doc.get("artifacts") or []
        if isinstance(a, dict)
    ]
    out.update(
        {
            "job": full_name,
            "url": str(doc.get("url") or ""),
            "displayName": str(doc.get("fullDisplayName") or doc.get("displayName") or ""),
            "description": doc.get("description"),
            "estimatedDurationMs": doc.get("estimatedDuration"),
            "builtOn": doc.get("builtOn") or "",
            "keepLog": bool(doc.get("keepLog", False)),
            "queueId": doc.get("queueId"),
            "causes": causes(doc),
            "parameters": parameters(doc),
            "tests": test_summary(doc),
            "artifacts": artifacts[:MAX_ARTIFACTS],
            "artifactsOmitted": max(len(artifacts) - MAX_ARTIFACTS, 0),
            "changes": changes[:MAX_CHANGES],
            "changesOmitted": max(len(changes) - MAX_CHANGES, 0),
            "culprits": [str(c.get("fullName")) for c in doc.get("culprits") or [] if isinstance(c, dict) and c.get("fullName")],
            "previousBuildNumber": (doc.get("previousBuild") or {}).get("number"),
            "nextBuildNumber": (doc.get("nextBuild") or {}).get("number"),
        }
    )
    executor = doc.get("executor")
    if building and isinstance(executor, dict):
        out["progressPercent"] = executor.get("progress")
        out["likelyStuck"] = bool(executor.get("likelyStuck", False))
    return out


def _size(value):
    try:
        return max(0, int(str(value).strip()))
    except (TypeError, ValueError):
        return None


def get_build_log(ctx, job, build, tail_lines, match, max_bytes):
    """The end of a build's console log: at most `max_bytes` from its end, then the last
    `tail_lines` lines, or the lines that match `match` (a case-insensitive regular expression)."""
    full_name, from_url = _job(ctx, job)
    ref = names.build_ref(build if str(build or "").strip() else (from_url or ""))
    tail_lines = clamp(tail_lines, 1, 5000, "tailLines")
    pattern = None
    match = text(match, "match", required=False, limit=500)
    if match:
        try:
            pattern = re.compile(match, re.I)
        except re.error as exc:
            raise RwError("invalid_input", f"match is not a regular expression: {exc}") from None
    base = names.item_path(full_name)
    try:
        doc = client.get_json(ctx, f"{base}/{ref}/api/json", {"tree": "number,result,building,url"})
    except RwError as exc:
        raise _not_found(exc, _no_build(ref, full_name)) from None
    number = doc.get("number")
    if not isinstance(number, int):
        raise RwError("internal", f"Jenkins named no build number for {ref} of {full_name!r}")
    log_path = f"{base}/{number}/logText/progressiveText"
    # HEAD first: X-Text-Size says how long the log is, so only its end is downloaded.
    size = None
    try:
        head = client.request(ctx, log_path, {"start": 0}, LOG_HEADERS, head=True, accept="text/plain")
        size = _size(head.headers.get("x-text-size"))
    except RwError as exc:
        if (exc.details or {}).get("status") not in (405, 501):
            raise
    start = max(0, size - max_bytes) if size is not None else 0
    answer = client.request(ctx, log_path, {"start": start}, LOG_HEADERS, accept="text/plain")
    body = answer.body
    total = _size(answer.headers.get("x-text-size"))
    if size is None and len(body.encode("utf-8", "replace")) > max_bytes:
        body = body.encode("utf-8", "replace")[-max_bytes:].decode("utf-8", "replace")
        start = max(0, (total or 0) - max_bytes)
    lines = body.splitlines()
    if start > 0 and lines:
        lines = lines[1:]           # the first line is cut mid-way
    out = {
        "job": full_name,
        "number": number,
        "result": doc.get("result"),
        "building": bool(doc.get("building")) or answer.headers.get("x-more-data", "").lower() == "true",
        "sizeBytes": total if total is not None else size,
        "fromByte": start,
        "truncated": start > 0,
        "windowLines": len(lines),
    }
    if pattern is not None:
        found = [{"line": i + 1, "text": line[:2000]} for i, line in enumerate(lines) if pattern.search(line)]
        out["match"] = match
        out["matchCount"] = len(found)
        out["matches"] = found[-MAX_MATCHES:]
        out["text"] = ""
        return out
    kept = lines[-tail_lines:]
    out["firstLine"] = len(lines) - len(kept) + 1 if kept else 0
    out["text"] = "\n".join(line[:4000] for line in kept)
    return out


def list_queue(ctx, folder):
    """Builds waiting to start: the job, how long it has waited, and why (Jenkins' own words)."""
    prefix = ""
    if str(folder or "").strip():
        prefix, _ = names.parse_item(folder, "folder")
    doc = client.get_json(
        ctx,
        "/queue/api/json",
        {"tree": f"items[id,inQueueSince,why,blocked,buildable,stuck,task[name,fullName,url],actions[{CAUSES}]]"},
    )
    now = millis(ctx.now())
    rows = []
    for item in doc.get("items") or []:
        if not isinstance(item, dict):
            continue
        task = item.get("task") or {}
        job = str(task.get("fullName") or task.get("name") or "")
        if prefix and not (job == prefix or job.startswith(prefix + "/")):
            continue
        since = item.get("inQueueSince")
        rows.append(
            {
                "id": item.get("id"),
                "job": job,
                "url": str(task.get("url") or ""),
                "waitingSince": iso(since),
                "waitingMs": max(0, now - int(since)) if isinstance(since, (int, float)) and since > 0 else None,
                "why": str(item.get("why") or ""),
                "blocked": bool(item.get("blocked", False)),
                "buildable": bool(item.get("buildable", False)),
                "stuck": bool(item.get("stuck", False)),
                "causes": causes(item),
            }
        )
    rows.sort(key=lambda r: r["waitingSince"] or "")
    return {"folder": prefix, "total": len(rows), "items": rows}
