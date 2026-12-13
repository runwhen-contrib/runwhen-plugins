"""Bounded GitHub API calls; runner credentials expand inside curl, never in task argv."""

import json
import os
import re
import subprocess

from runwhen_capability.rwerrors import RwError

API = "https://api.github.com"
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_.-]{1,100}\Z")


def identifier(value):
    value = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise RwError("invalid_input", "Expected a positive GitHub database ID")
    return value


def repository(value):
    if (
        not isinstance(value, str)
        or not _REPO.fullmatch(value)
        or any(p in (".", "..") for p in value.split("/"))
    ):
        raise RwError("invalid_input", "Expected a GitHub owner/repository name")
    return value


def argv(path, *, method="GET", body=None, app=False):
    token = "GITHUB_APP_JWT" if app else "GITHUB_INSTALLATION_TOKEN"
    args = [
        "curl",
        "-sS",
        "--max-time",
        "20",
        "-i",
        "-X",
        method,
        API + path,
        "-H",
        "Accept: application/vnd.github+json",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
    ]
    if body is not None:
        args += [
            "-H",
            "Content-Type: application/json",
            "--data",
            json.dumps(body, separators=(",", ":"), sort_keys=True),
        ]
    return args + [
        "--variable",
        "%" + token,
        "--expand-header",
        "Authorization: Bearer {{" + token + ":trim}}",
        "-w",
        "\n%{http_code}",
    ]


def call(ctx, path, *, method="GET", body=None, app=False, write=False, paginate=False):
    # Paths are constructed solely from validated IDs and repository names in this item.
    if not path.startswith("/") or any(c in path for c in "\r\n\x00"):
        raise RwError("invalid_input", "Invalid GitHub API path")
    try:
        response = ctx.run(argv(path, method=method, body=body, app=app), timeout=25, check=False)
    except (subprocess.TimeoutExpired, OSError):
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API unavailable",
        ) from None
    if response.returncode:
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API unavailable",
        )
    raw, _, status = response.stdout.rstrip().rpartition("\n")
    if status == "429":
        raise RwError("rate_limited", "GitHub rate limited; defer without retrying writes")
    if status in ("401", "403"):
        raise RwError(
            "permission_denied", "GitHub denied access; verify installation and permissions"
        )
    if status == "404":
        raise RwError("not_found", "GitHub object or installation unavailable")
    if not status.startswith("2"):
        raise RwError(
            "internal" if write else "unreachable",
            "GitHub write outcome ambiguous; reconcile before retry"
            if write
            else "GitHub API request failed",
        )
    headers = {}
    while raw.startswith("HTTP/"):
        header, separator, raw = raw.replace("\r\n", "\n").partition("\n\n")
        if not separator:
            raise RwError("internal", "GitHub response headers invalid")
        headers = {
            k.strip().lower(): v.strip()
            for line in header.splitlines()[1:]
            for k, sep, v in [line.partition(":")]
            if sep
        }
    try:
        doc = json.loads(raw)
    except ValueError:
        raise RwError(
            "internal", "GitHub response invalid; reconcile writes before retry"
        ) from None
    if not isinstance(doc, (dict, list)):
        raise RwError("internal", "GitHub response invalid")
    return (doc, headers) if paginate else doc


def _body(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 65536:
        raise RwError("invalid_input", "Comment text must be nonempty and at most 65536 characters")
    return {"body": value}


def _object(doc, repo, number, kind, action="created"):
    comment_id = identifier(doc.get("id"))
    authority = identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
    return {
        "kind": "github/comment",
        "action": action,
        "id": authority + ":" + kind + ":" + repo + ":" + number + ":" + comment_id,
        "title": "GitHub " + kind + " comment " + comment_id,
        "url": "https://github.com/"
        + repo
        + "/pull/"
        + number
        + ("#issuecomment-" if kind == "issue" else "#discussion_r")
        + comment_id,
    }


def post(ctx, repo, number, text):
    repo, number = repository(repo), identifier(number)
    issue = call(ctx, "/repos/" + repo + "/issues/" + number)
    if not isinstance(issue.get("pull_request"), dict):
        raise RwError("invalid_input", "Target must be a pull request")
    doc = call(
        ctx,
        "/repos/" + repo + "/issues/" + number + "/comments",
        method="POST",
        body=_body(text),
        write=True,
    )
    return {"objects": [_object(doc, repo, number, "issue")]}


def reply(ctx, repo, number, comment_id, text):
    repo, number, comment_id = repository(repo), identifier(number), identifier(comment_id)
    target = call(ctx, "/repos/" + repo + "/pulls/comments/" + comment_id)
    if target.get("pull_request_url") != API + "/repos/" + repo + "/pulls/" + number:
        raise RwError("permission_denied", "Review comment belongs to another PR")
    # GitHub replies must target the top-level comment, never another reply.
    root = identifier(target.get("in_reply_to_id") or comment_id)
    doc = call(
        ctx,
        "/repos/" + repo + "/pulls/" + number + "/comments/" + root + "/replies",
        method="POST",
        body=_body(text),
        write=True,
    )
    return {"objects": [_object(doc, repo, number, "review")]}


def update(ctx, object_id, text):
    parts = object_id.split(":") if isinstance(object_id, str) else []
    if (
        len(parts) != 5
        or parts[0] != os.environ.get("GITHUB_INSTALLATION_ID")
        or parts[1] not in ("issue", "review")
    ):
        raise RwError(
            "invalid_input", "Use a github/comment object ID from this installation's ledger"
        )
    _, kind, repo, number, comment_id = parts
    repo, number, comment_id = repository(repo), identifier(number), identifier(comment_id)
    segment = "issues" if kind == "issue" else "pulls"
    path = "/repos/" + repo + "/" + segment + "/comments/" + comment_id
    existing = call(ctx, path)
    if str((existing.get("user") or {}).get("id")) != os.environ.get("GITHUB_BOT_USER_ID"):
        raise RwError("permission_denied", "Only this App bot's own comment may be updated")
    if (
        existing.get("issue_url" if kind == "issue" else "pull_request_url")
        != API + "/repos/" + repo + "/" + segment + "/" + number
    ):
        raise RwError("permission_denied", "GitHub ledger subject mismatch")
    text = _preserve_status_marker(existing, text, kind, number)
    doc = call(ctx, path, method="PATCH", body=_body(text), write=True)
    return {"objects": [_object(doc, repo, number, kind, "updated")]}


def read_pr(ctx, repo, number, head_sha="", expected_base_sha=""):
    repo, number = repository(repo), identifier(number)
    pr = call(ctx, "/repos/" + repo + "/pulls/" + number)
    actual = (pr.get("head") or {}).get("sha")
    if not isinstance(actual, str) or not re.fullmatch(r"[0-9a-f]{40,64}", actual):
        raise RwError("invalid_input", "GitHub PR head SHA unavailable")
    base = (pr.get("base") or {}).get("sha")
    if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise RwError("invalid_input", "GitHub PR base SHA unavailable")
    if expected_base_sha and base != expected_base_sha:
        raise RwError(
            "invalid_input", "PR base changed; review the new occurrence before publishing"
        )
    if head_sha and actual != head_sha:
        raise RwError(
            "invalid_input", "PR head changed; review the new occurrence before publishing"
        )
    files, complete, remaining = [], True, ctx.settings.max_patch_characters
    for page in range(1, (ctx.settings.max_files + 99) // 100 + 1):
        values = call(
            ctx, "/repos/" + repo + "/pulls/" + number + "/files?per_page=100&page=" + str(page)
        )
        if not isinstance(values, list):
            raise RwError("internal", "GitHub PR files response invalid")
        for value in values[: ctx.settings.max_files - len(files)]:
            patch = value.get("patch")
            missing = not isinstance(patch, str)
            patch = patch if isinstance(patch, str) else ""
            bounded = patch[:remaining]
            remaining -= len(bounded)
            truncated = missing or len(bounded) != len(patch)
            complete = complete and not truncated
            files.append(
                {
                    "filename": str(value.get("filename", ""))[:1024],
                    "status": str(value.get("status", ""))[:32],
                    "additions": int(value.get("additions", 0)),
                    "deletions": int(value.get("deletions", 0)),
                    "patch": bounded,
                    "patchIncomplete": truncated,
                }
            )
        if len(values) < 100 or len(files) >= ctx.settings.max_files:
            break
    complete = complete and len(files) == pr.get("changed_files")
    # Fence concurrent pushes after paginating; do not combine files from different heads.
    current = call(ctx, "/repos/" + repo + "/pulls/" + number)
    if (
        (current.get("head") or {}).get("sha") != actual
        or (current.get("base") or {}).get("sha") != base
        or current.get("changed_files") != pr.get("changed_files")
    ):
        raise RwError(
            "invalid_input",
            "PR head, base or changed-file snapshot moved during file fetch; retry a new read",
        )
    return {
        "pullRequest": {
            "repository": repo,
            "number": number,
            "headSha": actual,
            "baseSha": base,
            "title": str(pr.get("title", ""))[:1024],
            "body": str(pr.get("body") or "")[:65536],
            "files": files,
            "complete": complete,
        }
    }


_STATUS_MARKER = re.compile(
    r"<!-- runwhen-status:v1:([1-9][0-9]{0,19}):([1-9][0-9]{0,19}):(issue|review):([1-9][0-9]{0,19}) -->"
)


def _preserve_status_marker(existing, text, kind, number):
    body = existing.get("body") or ""
    found = list(_STATUS_MARKER.finditer(body))
    supplied = list(_STATUS_MARKER.finditer(text)) if isinstance(text, str) else []
    if not found:
        if supplied:
            raise RwError(
                "invalid_input", "Cannot add a RunWhen status marker to an ordinary comment"
            )
        return text
    if len(found) != 1 or not body.rstrip().endswith(found[0].group(0)):
        raise RwError("invalid_input", "RunWhen status marker needs reconciliation")
    match = found[0]
    expected_thread = (
        number if kind == "issue" else str(existing.get("in_reply_to_id") or existing.get("id"))
    )
    if (
        match.group(1) != os.environ.get("GITHUB_INSTALLATION_ID")
        or match.group(3) != kind
        or match.group(4) != expected_thread
    ):
        raise RwError("permission_denied", "RunWhen status marker belongs to another thread")
    marker = match.group(0)
    if supplied:
        if (
            len(supplied) != 1
            or supplied[0].group(0) != marker
            or not text.rstrip().endswith(marker)
        ):
            raise RwError("invalid_input", "Replacement text contains an unrelated status marker")
        text = text.rstrip()[: -len(marker)].rstrip()
    return text + "\n\n" + marker


def _status_pr_live(ctx, repo, number, head, base):
    current = call(ctx, "/repos/" + repo + "/pulls/" + number)
    return (
        str(current.get("number")) == number
        and current.get("state") == "open"
        and (current.get("head") or {}).get("sha") == head
        and (current.get("base") or {}).get("sha") == base
    )


def _sticky_comment(ctx, repo, number, kind, root, marker):
    bot = identifier(os.environ.get("GITHUB_BOT_USER_ID"))
    segment = "issues" if kind == "issue" else "pulls"
    found = []
    for page in range(1, ctx.settings.max_status_pages + 1):
        values = call(
            ctx,
            "/repos/"
            + repo
            + "/"
            + segment
            + "/"
            + number
            + "/comments?per_page=100&page="
            + str(page),
        )
        if not isinstance(values, list):
            raise RwError("internal", "GitHub status comment inventory invalid")
        for value in values:
            body = value.get("body") or ""
            if str((value.get("user") or {}).get("id")) != bot or marker not in body:
                continue
            if body.count(marker) != 1 or not body.rstrip().endswith(marker):
                raise RwError("invalid_input", "GitHub sticky marker needs reconciliation")
            if kind == "review" and str(value.get("in_reply_to_id") or value.get("id")) != root:
                raise RwError(
                    "permission_denied", "GitHub sticky marker belongs to another review thread"
                )
            found.append(value)
            if len(found) > 1:
                raise RwError(
                    "invalid_input", "Duplicate GitHub sticky comments require reconciliation"
                )
        if len(values) < 100:
            return found[0] if found else None
    raise RwError(
        "invalid_input", "GitHub status lookup exceeds bounded pages; reconcile before retry"
    )


def working_status(ctx, event, status=None):
    payload = event.get("payload") or {}
    if event.get("kind") in ("closed", "deleted") or payload.get("action") == "closed":
        return {"objects": []}
    if payload.get("installation") != os.environ.get("GITHUB_INSTALLATION_ID"):
        raise RwError("permission_denied", "Status target belongs to another installation")
    if not isinstance(status, dict):
        raise RwError("invalid_input", "Working status requires trusted run/episode context")
    run_id = identifier(status.get("runId"))
    identifier(status.get("episodeId"))
    identifier(status.get("sequence"))
    repo, number = repository(payload.get("repository")), identifier(payload.get("number"))
    head, base = _sha(payload.get("head_sha")), _sha(payload.get("base_sha"))
    if not _status_pr_live(ctx, repo, number, head, base):
        return {"objects": []}
    kind, root = "issue", number
    if payload.get("comment_kind") == "review":
        kind = "review"
        target = call(
            ctx, "/repos/" + repo + "/pulls/comments/" + identifier(payload.get("comment_id"))
        )
        if target.get("pull_request_url") != API + "/repos/" + repo + "/pulls/" + number:
            raise RwError("permission_denied", "Status review comment belongs to another PR")
        root = identifier(target.get("in_reply_to_id") or target.get("id"))
    marker = (
        "<!-- runwhen-status:v1:"
        + identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
        + ":"
        + run_id
        + ":"
        + kind
        + ":"
        + root
        + " -->"
    )
    existing = _sticky_comment(ctx, repo, number, kind, root, marker)
    # Approval and the bounded lookup can outlive a push/close; fence once more immediately before writing.
    if not _status_pr_live(ctx, repo, number, head, base):
        return {"objects": []}
    body = {"body": "Working…\n\n" + marker}
    segment = "issues" if kind == "issue" else "pulls"
    if existing is not None:
        path = "/repos/" + repo + "/" + segment + "/comments/" + identifier(existing.get("id"))
        doc = call(ctx, path, method="PATCH", body=body, write=True)
        return {"objects": [_object(doc, repo, number, kind, "updated")]}
    path = (
        "/repos/" + repo + "/issues/" + number + "/comments"
        if kind == "issue"
        else "/repos/" + repo + "/pulls/" + number + "/comments/" + root + "/replies"
    )
    doc = call(ctx, path, method="POST", body=body, write=True)
    return {"objects": [_object(doc, repo, number, kind)]}


CHECK_NAME = "RunWhen PR Review"
_CHECK_CONCLUSIONS = {
    "success",
    "failure",
    "neutral",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
}


def _sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40,64}", value):
        raise RwError("invalid_input", "Expected a GitHub commit SHA")
    return value


def check_body(status, conclusion, summary):
    if (
        status not in ("queued", "in_progress", "completed")
        or (status == "completed" and conclusion not in _CHECK_CONCLUSIONS)
        or (status != "completed" and conclusion)
    ):
        raise RwError("invalid_input", "Check status and conclusion are inconsistent")
    if not isinstance(summary, str) or len(summary) > 65535:
        raise RwError("invalid_input", "Check summary exceeds 65535 characters")
    body = {"status": status}
    if conclusion:
        body["conclusion"] = conclusion
    if summary:
        body["output"] = {"title": CHECK_NAME, "summary": summary}
    return body


def _check_owned(doc, head):
    if (
        str((doc.get("app") or {}).get("id")) != identifier(os.environ.get("GITHUB_APP_ID"))
        or doc.get("head_sha") != head
    ):
        raise RwError("permission_denied", "CheckRun belongs to another App or PR revision")
    identifier(doc.get("id"))
    return doc


def _check_object(doc, repo, action="updated"):
    return {
        "kind": "github/check-run",
        "id": identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
        + ":"
        + identifier(doc.get("id")),
        "url": "https://github.com/" + repo + "/runs/" + identifier(doc.get("id")),
        "title": CHECK_NAME,
        "action": action,
        "state": str(doc.get("status", "")),
    }


def _current_pr_head(ctx, repo, number, head, expected_base_sha=""):
    pr = call(ctx, "/repos/" + repo + "/pulls/" + number)
    if (
        str(pr.get("number")) != number
        or (pr.get("head") or {}).get("sha") != head
        or pr.get("state") != "open"
    ):
        raise RwError(
            "invalid_input", "PR is closed or its head changed before queued check creation"
        )
    if expected_base_sha and (pr.get("base") or {}).get("sha") != _sha(expected_base_sha):
        raise RwError("invalid_input", "PR base changed before queued check creation")


def create_check(ctx, repo, number, head_sha, external_id="", expected_base_sha=""):
    repo, number, head = repository(repo), identifier(number), _sha(head_sha)
    if not isinstance(external_id, str) or len(external_id) > 128:
        raise RwError("invalid_input", "Check external ID exceeds 128 characters")
    _current_pr_head(ctx, repo, number, head, expected_base_sha)
    body = {"name": CHECK_NAME, "head_sha": head, "status": "queued"}
    if external_id:
        body["external_id"] = external_id
    doc = call(ctx, "/repos/" + repo + "/check-runs", method="POST", body=body, write=True)
    return {"objects": [_check_object(_check_owned(doc, head), repo, "created")]}


def update_check(ctx, object_id, repo, number, head_sha, status, conclusion="", summary=""):
    repo, number, head = repository(repo), identifier(number), _sha(head_sha)
    parts = object_id.split(":") if isinstance(object_id, str) else []
    if len(parts) != 2 or parts[0] != os.environ.get("GITHUB_INSTALLATION_ID"):
        raise RwError("invalid_input", "Use a github/check-run ledger ID from this installation")
    check_id = identifier(parts[1])
    body = check_body(status, conclusion, summary)
    path = "/repos/" + repo + "/check-runs/" + check_id
    current = _check_owned(call(ctx, path), head)
    if current.get("status") == "completed":
        if status != "completed" or conclusion != current.get("conclusion"):
            raise RwError("invalid_input", "Completed CheckRun cannot rewind or change conclusion")
        return {"objects": [_check_object(current, repo)]}
    if status in ("queued", "in_progress"):
        _current_pr_head(ctx, repo, number, head)
    doc = call(ctx, path, method="PATCH", body=body, write=True)
    return {"objects": [_check_object(_check_owned(doc, head), repo)]}


def _episode_check(ctx, repo, head, external_id):
    app_id = identifier(os.environ.get("GITHUB_APP_ID"))
    found = []
    for page in range(1, ctx.settings.max_check_pages + 1):
        path = (
            "/repos/"
            + repo
            + "/commits/"
            + head
            + "/check-runs?check_name=RunWhen%20PR%20Review&filter=all&per_page=100&page="
            + str(page)
        )
        result = call(ctx, path)
        values = result.get("check_runs")
        total = result.get("total_count")
        if (
            not isinstance(values, list)
            or not isinstance(total, int)
            or isinstance(total, bool)
            or total < 0
        ):
            raise RwError("internal", "GitHub CheckRun inventory invalid")
        found.extend(
            v
            for v in values
            if str((v.get("app") or {}).get("id")) == app_id and v.get("external_id") == external_id
        )
        if len(found) > 1:
            raise RwError("invalid_input", "Duplicate episode CheckRuns require reconciliation")
        if page * 100 >= total:
            return _check_owned(found[0], head) if found else None
    raise RwError(
        "invalid_input", "GitHub CheckRun inventory exceeds bounded scan; reconcile before retry"
    )


def check_status(ctx, event, status):
    payload = event.get("payload") or {}
    if payload.get("event_type") != "pull_request":
        return {"objects": []}
    if payload.get("installation") != os.environ.get("GITHUB_INSTALLATION_ID") or not isinstance(
        status, dict
    ):
        raise RwError("permission_denied", "Check status target belongs to another installation")
    phase = status.get("phase")
    if phase not in ("queued", "completed", "cancelled"):
        raise RwError("invalid_input", "Unsupported lifecycle status phase")
    repo, number, head = (
        repository(payload.get("repository")),
        identifier(payload.get("number")),
        _sha(payload.get("head_sha")),
    )
    external_id = (
        "runwhen:" + identifier(status.get("runId")) + ":" + identifier(status.get("episodeId"))
    )
    current = _episode_check(ctx, repo, head, external_id)
    if current is not None and (current.get("status") == "completed" or phase == "queued"):
        return {"objects": [_check_object(current, repo)]}
    if phase == "queued":
        return create_check(ctx, repo, number, head, external_id, payload.get("base_sha", ""))
    conclusion = (
        "cancelled"
        if phase == "cancelled"
        else {"ok": "success", "failed": "failure", "skipped": "skipped"}.get(status.get("outcome"))
    )
    if conclusion is None:
        raise RwError("invalid_input", "Unsupported lifecycle completion outcome")
    summary = "RunWhen review " + phase + "."
    reason = status.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 2000:
        raise RwError("invalid_input", "Lifecycle status reason exceeds 2000 characters")
    if reason:
        summary += " " + reason
    body = check_body("completed", conclusion, summary)
    if current is not None:
        doc = call(
            ctx,
            "/repos/" + repo + "/check-runs/" + identifier(current["id"]),
            method="PATCH",
            body=body,
            write=True,
        )
        return {"objects": [_check_object(_check_owned(doc, head), repo)]}
    # Cancellation/completion of an old head is intentional; only queued creation fences current open PR state.
    body.update(name=CHECK_NAME, head_sha=head, external_id=external_id)
    doc = call(ctx, "/repos/" + repo + "/check-runs", method="POST", body=body, write=True)
    return {"objects": [_check_object(_check_owned(doc, head), repo, "created")]}
