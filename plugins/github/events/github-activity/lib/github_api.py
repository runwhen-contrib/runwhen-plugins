"""Bounded GitHub API calls; runner credentials expand inside curl, never in task argv."""

import json
import os
import re
import subprocess
from fnmatch import fnmatchcase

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


def _text(value, limit=65536):
    if not isinstance(value, str) or len(value) > limit:
        raise RwError("invalid_input", "GitHub text exceeds the configured source bound")
    return value


def _ref(value):
    try:
        value = json.loads(value)
    except (ValueError, TypeError):
        raise RwError("invalid_input", "GitHub reference must be a JSON object") from None
    if not isinstance(value, dict):
        raise RwError("invalid_input", "GitHub reference must be a JSON object")
    return value


def bind_comment(comment, ref, kind, edit=None, *, original_body):
    if (
        str(comment.get("id")) != ref.get("comment_id")
        or comment.get("updated_at") != ref.get("version")
        or kind != ref.get("comment_kind")
    ):
        raise RwError(
            "permission_denied", "GitHub comment no longer matches the verified occurrence"
        )
    if (
        not isinstance(original_body, str)
        or comment.get("body") != original_body
        or not isinstance(edit, dict)
        or edit.get("body") != original_body
        or edit.get("updatedAt") != ref.get("version")
    ):
        raise RwError(
            "permission_denied", "GitHub comment content differs from its recorded occurrence"
        )
    if ref.get("action") == "created":
        if (
            comment.get("created_at") != ref.get("version")
            or edit.get("lastEditedAt") is not None
            or edit.get("editor") is not None
        ):
            raise RwError("permission_denied", "GitHub comment changed before refetch")
        actor = str((comment.get("user") or {}).get("id", ""))
    elif ref.get("action") == "edited":
        if (
            not isinstance(edit, dict)
            or edit.get("lastEditedAt") != ref.get("version")
            or edit.get("updatedAt") != ref.get("version")
            or edit.get("body") != comment.get("body")
        ):
            raise RwError(
                "permission_denied", "GitHub editor or content cannot be bound to the verified edit"
            )
        actor = str((edit.get("editor") or {}).get("databaseId", ""))
    else:
        raise RwError("invalid_input", "Unsupported GitHub comment action")
    if actor != ref.get("actor"):
        raise RwError("permission_denied", "GitHub initiating actor changed before refetch")
    return identifier(actor)


def envelope(comment, ref, kind, actor, bot_id, bot_login):
    text = _text(comment.get("body") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,100}\[bot\]", bot_login):
        raise RwError("permission_denied", "Verified GitHub App bot login unavailable")
    addressed = bool(
        re.search(
            r"(?<![A-Za-z0-9_\-])@" + re.escape(bot_login) + r"(?![A-Za-z0-9_\-\[])",
            text,
            re.IGNORECASE,
        )
    )
    is_self = str((comment.get("user") or {}).get("id")) == bot_id
    payload = {
        "event_type": "issue_comment" if kind == "issue" else "pull_request_review_comment",
        "action": ref["action"],
        "installation": ref["installation"],
        "repository": ref["repository"],
        "owner": ref["repository"].split("/")[0],
        "repo": ref["repository"].split("/")[1],
        "repository_id": ref["repository_id"],
        "number": ref["number"],
        "comment_id": ref["comment_id"],
        "comment_kind": kind,
        "text": "" if is_self else text,
        "author": str((comment.get("user") or {}).get("id", "")),
        "addressed_bot": addressed,
    }
    return {
        "version": ref["version"] + ":" + kind + ":" + ref["comment_id"] + ":" + ref["guid"],
        "kind": "created" if addressed and ref["action"] == "created" else "updated",
        "subject": {"type": "pull-request", "key": ref["repository"] + "#" + ref["number"]},
        "actor": {"authority": ref["installation"], "id": actor},
        "self": is_self,
        "payload": payload,
    }


def refetch(ctx, ref, kind, original_comment):
    ref = _ref(ref)
    if ref.get("action") == "deleted":
        return []  # Deleting one comment never closes its PR subject.
    if ref.get("installation") != os.environ.get("GITHUB_INSTALLATION_ID"):
        raise RwError("permission_denied", "GitHub installation does not match connection")
    repo = repository(ref.get("repository"))
    repo_id, number, comment_id = (
        identifier(ref.get(k)) for k in ("repository_id", "number", "comment_id")
    )
    repo_doc = call(ctx, "/repos/" + repo)
    if (
        str(repo_doc.get("id")) != repo_id
        or str(repo_doc.get("full_name", "")).lower() != repo.lower()
    ):
        raise RwError("permission_denied", "GitHub repository ID does not match reference")
    segment = "issues" if kind == "issue" else "pulls"
    comment = call(ctx, "/repos/" + repo + "/" + segment + "/comments/" + comment_id)
    subject_url = comment.get("issue_url" if kind == "issue" else "pull_request_url")
    expected = API + "/repos/" + repo + "/" + segment + "/" + number
    if subject_url != expected:
        raise RwError("permission_denied", "GitHub comment belongs to another PR")
    if kind == "issue":
        issue = call(ctx, "/repos/" + repo + "/issues/" + number)
        if not isinstance(issue.get("pull_request"), dict):
            return []
    node_id = comment.get("node_id")
    if not isinstance(node_id, str) or not node_id or len(node_id) > 200:
        raise RwError("permission_denied", "GitHub comment has no verifiable node identity")
    typename = "IssueComment" if kind == "issue" else "PullRequestReviewComment"
    query = (
        "query($id:ID!){node(id:$id){... on "
        + typename
        + "{body updatedAt lastEditedAt editor{... on User{databaseId} ... on Bot{databaseId}}}}}"
    )
    result = call(
        ctx, "/graphql", method="POST", body={"query": query, "variables": {"id": node_id}}
    )
    if result.get("errors"):
        raise RwError("permission_denied", "GitHub editor cannot be verified")
    edit = (result.get("data") or {}).get("node")
    actor = bind_comment(comment, ref, kind, edit, original_body=original_comment.get("body"))
    event = envelope(
        comment,
        ref,
        kind,
        actor,
        identifier(os.environ.get("GITHUB_BOT_USER_ID")),
        os.environ.get("GITHUB_BOT_LOGIN", ""),
    )
    pr = call(ctx, "/repos/" + repo + "/pulls/" + number)
    head, base = (pr.get("head") or {}).get("sha"), (pr.get("base") or {}).get("sha")
    if str(pr.get("number")) != number or any(
        not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", value)
        for value in (head, base)
    ):
        raise RwError("permission_denied", "GitHub comment PR snapshot is unavailable")
    event["payload"].update(head_sha=head, base_sha=base)
    return [event]


def _delivery(ctx, ref):
    guid = ref.get("guid")
    if not isinstance(guid, str) or not re.fullmatch(
        r"[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}", guid
    ):
        raise RwError("invalid_input", "Expected a GitHub delivery GUID")
    # Delivery GUID is not the numeric REST delivery ID. Search a bounded set and fail rather than substitute.
    path = "/app/hook/deliveries?per_page=100"
    seen = set()
    for _ in range(ctx.settings.max_delivery_pages):
        if path in seen:
            raise RwError("internal", "GitHub delivery pagination loop")
        seen.add(path)
        items, headers = call(ctx, path, app=True, paginate=True)
        if not isinstance(items, list):
            raise RwError("internal", "GitHub delivery page invalid")
        for item in items:
            if item.get("guid") == guid:
                delivery = call(ctx, "/app/hook/deliveries/" + identifier(item.get("id")), app=True)
                if delivery.get("guid") != guid:
                    raise RwError("permission_denied", "GitHub delivery identity mismatch")
                return delivery
        link = re.search(
            r'<(https://api\.github\.com/app/hook/deliveries\?[^>]+)>;\s*rel="next"',
            headers.get("link", ""),
        )
        if not link:
            break
        path = link.group(1)[len(API) :]
        if not re.fullmatch(r"/app/hook/deliveries\?[A-Za-z0-9_%=&.-]{1,1000}", path):
            raise RwError(
                "permission_denied", "GitHub delivery next link is not an approved API path"
            )
    raise RwError("not_found", "GitHub delivery unavailable in bounded history; request redelivery")


def _same(actual, expected, message):
    if str(actual) != str(expected):
        raise RwError("permission_denied", message)


def _repos(values):
    if not isinstance(values, list) or len(values) > 500:
        raise RwError(
            "invalid_input", "GitHub installation repository list exceeds 500; do not truncate"
        )
    return [
        {
            "id": identifier(v.get("id")),
            "full_name": repository(v.get("full_name")),
            "private": bool(v.get("private")),
        }
        for v in values
    ]


def activity(ctx, value):
    ref = _ref(value)
    authority = os.environ.get("GITHUB_INSTALLATION_ID")
    if not authority or ref.get("installation") != authority:
        raise RwError("permission_denied", "GitHub installation does not match connection")
    delivery = _delivery(ctx, ref)
    body = (delivery.get("request") or {}).get("payload")
    if not isinstance(body, dict):
        raise RwError("invalid_input", "GitHub recorded delivery payload unavailable")
    event_type, action = delivery.get("event"), body.get("action")
    _same(event_type, ref.get("event_type"), "GitHub delivery event type mismatch")
    _same(action, ref.get("action"), "GitHub delivery action mismatch")
    _same(
        (body.get("installation") or {}).get("id"),
        authority,
        "GitHub delivery installation mismatch",
    )
    actor = identifier((body.get("sender") or {}).get("id"))
    _same(actor, ref.get("actor"), "GitHub delivery initiating actor mismatch")
    if event_type in ("issue_comment", "pull_request_review_comment"):
        repo = body.get("repository") or {}
        subject = body.get("issue") if event_type == "issue_comment" else body.get("pull_request")
        if not isinstance(subject, dict) or (
            event_type == "issue_comment" and not isinstance(subject.get("pull_request"), dict)
        ):
            return []
        comment = body.get("comment") or {}
        _same(repo.get("id"), ref.get("repository_id"), "GitHub delivery repository mismatch")
        _same(subject.get("number"), ref.get("number"), "GitHub delivery PR mismatch")
        _same(comment.get("updated_at"), ref.get("version"), "GitHub delivery version mismatch")
        kind = "issue" if event_type == "issue_comment" else "review"
        _same(comment.get("id"), ref.get("comment_id"), "GitHub delivery comment ID mismatch")
        _same(kind, ref.get("comment_kind"), "GitHub delivery comment kind mismatch")
        _same(
            repo.get("full_name"), ref.get("repository"), "GitHub delivery repository name mismatch"
        )
        direct = {
            "guid": ref["guid"],
            "repository": repository(repo.get("full_name")),
            "owner": repository(repo.get("full_name")).split("/")[0],
            "repo": repository(repo.get("full_name")).split("/")[1],
            "repository_id": identifier(repo.get("id")),
            "number": identifier(subject.get("number")),
            "comment_id": identifier(comment.get("id")),
            "comment_kind": kind,
            "installation": authority,
            "actor": actor,
            "action": action,
            "version": comment.get("updated_at"),
        }
        return refetch(ctx, json.dumps(direct), kind, comment)
    if event_type == "pull_request":
        pr, repo = body.get("pull_request") or {}, body.get("repository") or {}
        _same(repo.get("id"), ref.get("repository_id"), "GitHub delivery repository mismatch")
        _same(pr.get("number"), ref.get("number"), "GitHub delivery PR mismatch")
        head = pr.get("head") or {}
        base = pr.get("base") or {}
        version = str(pr.get("updated_at", "")) + ":" + str(action) + ":" + str(head.get("sha", ""))
        _same(version, ref.get("version"), "GitHub delivery PR version mismatch")
        kinds = {
            "opened": "created",
            "reopened": "created",
            "ready_for_review": "created",
            "synchronize": "updated",
            "closed": "closed",
        }
        if action not in kinds:
            return []
        repo_name = repository(repo.get("full_name"))
        current = call(ctx, "/repos/" + repo_name + "/pulls/" + identifier(pr.get("number")))
        expected_state = "closed" if action == "closed" else "open"
        if (
            str(current.get("number")) != str(pr.get("number"))
            or (current.get("head") or {}).get("sha") != head.get("sha")
            or current.get("updated_at") != pr.get("updated_at")
            or current.get("state") != expected_state
            or bool(current.get("merged")) != bool(pr.get("merged"))
        ):
            raise RwError(
                "permission_denied", "GitHub PR changed before refetch; stale occurrence rejected"
            )
        payload = {
            "event_type": event_type,
            "action": action,
            "installation": authority,
            "repository": repository(repo.get("full_name")),
            "owner": repository(repo.get("full_name")).split("/")[0],
            "repo": repository(repo.get("full_name")).split("/")[1],
            "repository_id": identifier(repo.get("id")),
            "number": identifier(pr.get("number")),
            "head_sha": _text(head.get("sha", ""), 64),
            "base_sha": _text(base.get("sha", ""), 64),
            "base_ref": _text(base.get("ref", ""), 256),
            "head_ref": _text(head.get("ref", ""), 256),
            "title": _text(pr.get("title", ""), 1024),
            "body": _text(pr.get("body") or ""),
            "author": identifier((pr.get("user") or {}).get("id")),
            "author_login": _text((pr.get("user") or {}).get("login", ""), 100),
            "draft": bool(pr.get("draft")),
            "merged": bool(pr.get("merged")),
            "html_url": _text(pr.get("html_url", ""), 2048),
            "labels": [
                _text(label.get("name", ""), 100) for label in (pr.get("labels") or [])[:100]
            ],
            "addressed_bot": False,
        }
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", payload["head_sha"]) or len(version) > 128:
            raise RwError("invalid_input", "GitHub PR occurrence has invalid version or SHA")
        return [
            {
                "version": (str(action) + ":" + str(pr.get("updated_at", "")) + ":" + head["sha"])
                if action in ("closed", "reopened")
                else str(action) + ":" + head["sha"],
                "kind": kinds[action],
                "subject": {
                    "type": "pull-request",
                    "key": payload["repository"] + "#" + payload["number"],
                    "external_id": head["sha"],
                },
                "actor": {"authority": authority, "id": actor},
                "self": False,
                "payload": payload,
            }
        ]
    if event_type in ("installation", "installation_repositories"):
        _same(
            ref.get("version"), ref.get("guid"), "GitHub installation occurrence version mismatch"
        )
        kinds = {
            "created": "created",
            "unsuspend": "created",
            "deleted": "closed",
            "suspend": "closed",
            "added": "updated",
            "removed": "updated",
            "new_permissions_accepted": "updated",
        }
        if action not in kinds:
            return []
        install = body.get("installation") or {}
        try:
            current = call(ctx, "/app/installations/" + authority, app=True)
        except RwError as exc:
            if action != "deleted" or exc.code != "not_found":
                raise
            current = None
        if action == "deleted":
            if current is not None:
                raise RwError("permission_denied", "GitHub installation deletion is stale")
        elif current is None or str(current.get("id")) != authority:
            raise RwError("permission_denied", "GitHub installation identity is unavailable")
        elif action in ("suspend", "unsuspend", "created") and bool(
            current.get("suspended_at")
        ) != (action == "suspend"):
            raise RwError("permission_denied", "GitHub installation lifecycle occurrence is stale")
        if event_type == "installation_repositories":
            # Compare a complete bounded current inventory; never apply an old removal after re-addition.
            visible = set()
            for page in range(1, 6):
                page_doc = call(ctx, "/installation/repositories?per_page=100&page=" + str(page))
                total = page_doc.get("total_count")
                values = page_doc.get("repositories")
                if (
                    not isinstance(total, int)
                    or isinstance(total, bool)
                    or total < 0
                    or total > 500
                    or not isinstance(values, list)
                ):
                    raise RwError(
                        "invalid_input",
                        "GitHub installation inventory unavailable or exceeds 500 repositories",
                    )
                visible.update(identifier(value.get("id")) for value in values)
                if len(visible) >= total:
                    break
            else:
                raise RwError("invalid_input", "GitHub installation inventory incomplete")
            removed = {r["id"] for r in _repos(body.get("repositories_removed") or [])}
            added = {r["id"] for r in _repos(body.get("repositories_added") or [])}
            if removed & visible or not added <= visible:
                raise RwError(
                    "permission_denied", "GitHub repository lifecycle occurrence is stale"
                )
        payload = {
            "event_type": event_type,
            "action": action,
            "installation": authority,
            "repository_selection": _text(install.get("repository_selection", ""), 20),
            "repositories_added": _repos(
                body.get("repositories_added") or body.get("repositories") or []
            ),
            "repositories_removed": _repos(body.get("repositories_removed") or []),
            "suspended": bool(install.get("suspended_at")) or action == "suspend",
            "delivery_id": ref["guid"],
            "addressed_bot": False,
        }
        return [
            {
                "version": ref["guid"],
                "kind": kinds[action],
                "subject": {"type": "installation", "key": authority},
                "actor": {"authority": authority, "id": actor},
                "self": False,
                "payload": payload,
            }
        ]
    return []


def review_filter(
    event,
    auto_review,
    review_on_push,
    include_drafts,
    base_branches,
    title_contains,
    body_contains,
    ignore_title_keywords=None,
):
    payload = event.get("payload") or {}
    if payload.get("event_type") in ("issue_comment", "pull_request_review_comment"):
        accepted = payload.get("addressed_bot") is True
        return (
            {"decision": "accept"}
            if accepted
            else {"decision": "skip", "reason": "Comment does not address this App bot"}
        )
    if payload.get("event_type") != "pull_request":
        return {
            "decision": "skip",
            "reason": "Installation activity is handled without an agent turn",
        }
    if payload.get("draft") and not include_drafts and payload.get("action") != "ready_for_review":
        return {"decision": "skip", "reason": "Draft PR is excluded"}
    if base_branches and not any(
        fnmatchcase(str(payload.get("base_ref", "")), pattern) for pattern in base_branches
    ):
        return {"decision": "skip", "reason": "Base branch is excluded"}
    title = str(payload.get("title", "")).casefold()
    if any(word.casefold() in title for word in (ignore_title_keywords or [])):
        return {"decision": "skip", "reason": "Title contains an excluded keyword"}
    if title_contains and title_contains.casefold() not in title:
        return {"decision": "skip", "reason": "Title does not match"}
    if payload.get("action") == "synchronize" and not review_on_push:
        return {"decision": "skip", "reason": "Review on push is disabled"}
    # The description keyword substitutes only for auto-review; all earlier gates remain hard filters.
    if not auto_review and (
        not body_contains.strip()
        or body_contains.strip().casefold() not in str(payload.get("body", "")).casefold()
    ):
        return {
            "decision": "skip",
            "reason": "Automatic review is off and description has no review keyword",
        }
    return {"decision": "accept"}
