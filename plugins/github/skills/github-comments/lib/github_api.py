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
    doc = call(ctx, path, method="PATCH", body=_body(text), write=True)
    return {"objects": [_object(doc, repo, number, kind, "updated")]}


def read_pr(ctx, repo, number, head_sha=""):
    repo, number = repository(repo), identifier(number)
    pr = call(ctx, "/repos/" + repo + "/pulls/" + number)
    actual = (pr.get("head") or {}).get("sha")
    if not isinstance(actual, str) or not re.fullmatch(r"[0-9a-f]{40,64}", actual):
        raise RwError("invalid_input", "GitHub PR head SHA unavailable")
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
    if (current.get("head") or {}).get("sha") != actual:
        raise RwError("invalid_input", "PR head changed during file fetch; retry a new read")
    return {
        "pullRequest": {
            "repository": repo,
            "number": number,
            "headSha": actual,
            "baseSha": str((pr.get("base") or {}).get("sha", "")),
            "title": str(pr.get("title", ""))[:1024],
            "body": str(pr.get("body") or "")[:65536],
            "files": files,
            "complete": complete,
        }
    }


def working_status(ctx, event):
    payload = event.get("payload") or {}
    if payload.get("installation") != os.environ.get("GITHUB_INSTALLATION_ID"):
        raise RwError("permission_denied", "Status target belongs to another installation")
    if payload.get("comment_kind") == "review":
        return reply(
            ctx,
            payload.get("repository"),
            payload.get("number"),
            payload.get("comment_id"),
            "Working…",
        )
    return post(ctx, payload.get("repository"), payload.get("number"), "Working…")
