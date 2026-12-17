"""The job.failing event: a job started failing (created), failed again (updated), recovered
(closed) or was deleted while failing (deleted). The subject is the job, so one run follows one
red streak, from the first failed build to the build that passes again.

Jenkins has no "builds completed since" query and no webhook without a plugin, so the poll walks the
jobs in scope (one nested ?tree= request per DEPTH folder levels) and reads each job's last completed
build. Times come from the controller's own clock (build start + duration), never the runner's, so
clock skew cannot hide a build. The cursor holds:

- start: the latest completion when the subscription began; nothing that completed by then is
  ever emitted, so a new subscription starts from the present;
- mark: the latest completion time seen (UTC ms, the controller's clock);
- recent: `<full name>#<number>` of builds already handled that completed within the overlap
  window before `mark`, so a late-visible build is handled once;
- failing: the jobs in a red streak, full name -> the build number that started it.

A job whose last completed build ended after `mark - overlap` is a candidate; its newest builds are
read (one request) and each build not handled yet is applied in completion order: FAILURE or
UNSTABLE opens a streak (created) or continues it (updated); SUCCESS ends a streak (closed);
ABORTED and NOT_BUILT change nothing. The first run (empty cursor) only sets `mark`, so a new
subscription starts from the present: a job already red opens a run at its next failure.
"""

import hashlib
import json

from . import client, names
from .errors import RwError
from .util import causes, clamp, completed_at, iso, parameters, triggers, text
from .walk import walk

CURSOR_VERSION = 1
FAILING = ("FAILURE", "UNSTABLE")
POLL_FIELDS = "name,fullName,fullDisplayName,url,lastCompletedBuild[number,result,timestamp,duration]"
BUILD_FIELDS = (
    "number,url,result,building,timestamp,duration,description,builtOn,"
    "actions[causes[shortDescription,userId,userName,upstreamProject,upstreamBuild,upstreamUrl],parameters[name,value]]"
)
RECENT_BUILDS = 10
MAX_FAILING = 2000
MAX_RECENT = 2000
MAX_EVENTS = 500


def subject_key(full_name):
    """The full name, or (when longer than the envelope allows) its head plus a hash."""
    if len(full_name) <= 255:
        return full_name
    digest = hashlib.sha256(full_name.encode()).hexdigest()[:16]
    return f"{full_name[:230]}#{digest}"


def parse_cursor(cursor):
    """(start, mark, recent {key: completed at}, failing {full name: first failing build})."""
    try:
        state = json.loads(cursor)
        mark = int(state["mark"])
        start = int(state.get("start") or 0)
        recent = {str(k): int(v) for k, v in (state.get("recent") or {}).items()}
        failing = {str(k): int(v) for k, v in (state.get("failing") or {}).items()}
        if state.get("v") != CURSOR_VERSION or mark < 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RwError("invalid_input", "cursor is not a job.failing cursor") from None
    return start, mark, recent, failing


def make_cursor(start, mark, recent, failing):
    if len(failing) > MAX_FAILING:
        failing = dict(sorted(failing.items(), key=lambda kv: kv[1], reverse=True)[:MAX_FAILING])
    if len(recent) > MAX_RECENT:
        recent = dict(sorted(recent.items(), key=lambda kv: kv[1], reverse=True)[:MAX_RECENT])
    return json.dumps(
        {"v": CURSOR_VERSION, "start": int(start), "mark": int(mark), "recent": recent, "failing": failing},
        separators=(",", ":"),
        sort_keys=True,
    )


def scope(filter_):
    """The folders to walk from the subscriptions' filter hint (`folder`), or [""] for all."""
    filter_ = filter_ if isinstance(filter_, dict) else {}
    folders = []
    for value in filter_.get("folder") or []:
        try:
            full, _ = names.parse_item(value, "folder")
        except RwError:
            continue
        if full not in folders:
            folders.append(full)
    # a folder inside another one in the list is already covered
    folders = [f for f in folders if not any(f.startswith(o + "/") for o in folders if o != f)]
    return sorted(folders) or [""]


def in_scope(full_name, roots):
    return any(not r or full_name == r or full_name.startswith(r + "/") for r in roots)


def payload(job, build, state, streak_start):
    full = job["fullName"]
    return {
        "jobKey": subject_key(full),
        "job": {
            "fullName": full,
            "displayName": str(job.get("fullDisplayName") or full),
            "url": str(job.get("url") or ""),
            "folder": names.parent(full),
            "folders": names.ancestors(full),
        },
        "build": {
            "number": build["number"],
            "result": build.get("result"),
            "url": str(build.get("url") or ""),
            "startedAt": iso(build.get("timestamp")),
            "completedAt": iso(completed_at(build)),
            "durationMs": build.get("duration"),
            "description": build.get("description"),
            "builtOn": build.get("builtOn") or "",
            "causes": causes(build),
            "triggers": triggers(build),
            "parameters": parameters(build),
        },
        "state": state,
        "failingSince": streak_start,
    }


def envelope(kind, job, build, state, streak_start, version=None):
    body = payload(job, build, state, streak_start)
    full = body["job"]["fullName"]
    result = build.get("result") or ""
    match = {"folder": body["job"]["folders"], "job": full, "trigger": body["build"]["triggers"]}
    if result:
        match["result"] = result
    return {
        "subject": {
            "type": "job",
            "key": subject_key(full),
            "external_id": f"{full} #{build['number']}"[:255],
            "title": f"{body['job']['displayName']} #{build['number']}: {result or state}"[:512],
            "state": state,
        },
        "kind": kind,
        "self": False,
        "version": version or f"{int(build['number']):010d}",
        "match": match,
        "payload": body,
    }


def _builds(ctx, full_name):
    doc = client.get_json(
        ctx, names.item_path(full_name) + "/api/json", {"tree": f"builds[{BUILD_FIELDS}]{{0,{RECENT_BUILDS}}}"}
    )
    return [b for b in doc.get("builds") or [] if isinstance(b, dict) and isinstance(b.get("number"), int)]


def poll(ctx, cursor, filter_, overlap_minutes, max_items):
    """(events oldest first, next cursor)."""
    roots = scope(filter_)
    overlap = clamp(overlap_minutes, 0, 240, "overlapMinutes") * 60_000
    first = not text(cursor, "cursor", required=False, limit=1_000_000)
    if not first:
        start, mark, recent, failing = parse_cursor(cursor)
    jobs, complete = [], True
    for root in roots:
        try:
            result = walk(ctx, [root], POLL_FIELDS, max_items)
        except RwError as exc:
            if not root or exc.code not in ("not_found", "permission_denied", "invalid_input"):
                raise
            ctx.error(exc.code, f"folder {root} from the subscriptions' filter cannot be read: {exc}", scope=root)
            complete = False
            continue
        jobs += [i for i in result.items if "children" not in i]
        complete = complete and result.complete
        for reason in result.reasons:
            ctx.error("internal", reason, scope="walk")
    latest = max((completed_at(j.get("lastCompletedBuild")) or 0 for j in jobs), default=0)

    if first:
        return [], make_cursor(latest, latest, {}, {})

    floor = max(mark - overlap, start)
    handled = dict(recent)
    candidates = [j for j in jobs if (completed_at(j.get("lastCompletedBuild")) or 0) > floor]
    found = []   # (completed at, full name, number, job, build)
    for job in candidates:
        try:
            builds = _builds(ctx, job["fullName"])
        except RwError as exc:
            if exc.code in ("not_found", "permission_denied"):
                ctx.error(exc.code, f"reading the builds of {job['fullName']} failed: {exc}", scope=job["fullName"])
                continue
            raise
        for build in builds:
            done = completed_at(build)
            if done is None or done <= floor or f"{job['fullName']}#{build['number']}" in handled:
                continue
            found.append((done, job["fullName"], build["number"], job, build))
    found.sort(key=lambda f: (f[0], f[1], f[2]))

    events = []
    new_mark = max([mark, latest] + [f[0] for f in found])
    for done, full, number, job, build in found:
        if len(events) >= MAX_EVENTS:
            new_mark = max(mark, min(new_mark, done - 1))   # the rest is read again next time
            break
        handled[f"{full}#{number}"] = done
        result_ = build.get("result")
        if result_ in FAILING:
            if full in failing:
                events.append(envelope("updated", job, build, "FAILING", failing[full]))
            else:
                failing[full] = number
                events.append(envelope("created", job, build, "FAILING", number))
        elif result_ == "SUCCESS" and full in failing:
            streak = failing.pop(full)
            events.append(envelope("closed", job, build, "PASSING", streak))

    # a job in a red streak that is gone from a complete walk of its folder was deleted
    if complete:
        present = {j["fullName"] for j in jobs}
        for full in sorted(failing):
            if in_scope(full, roots) and full not in present and len(events) < MAX_EVENTS:
                streak = failing.pop(full)
                events.append(
                    envelope("deleted", {"fullName": full}, {"number": streak}, "DELETED", streak, f"{streak:010d}~deleted")
                )

    keep_from = new_mark - overlap
    recent_next = {k: d for k, d in handled.items() if d > keep_from}
    return events, make_cursor(start, new_mark, recent_next, failing)
