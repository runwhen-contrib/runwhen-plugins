"""One PR conversation: reconcile the App's sticky comment and head-fenced Check Run."""

import hashlib
import os

import github_conversation_api as github
from runwhen_capability.rwerrors import RwError


def _target(target):
    repo = github.repository(str(target.get("owner", "")) + "/" + str(target.get("repo", "")))
    owner, name = repo.split("/")
    number = github.identifier(target.get("number"))
    return owner, name, number


def _message(message, operation_id):
    if not isinstance(operation_id, str) or not operation_id.strip() or len(operation_id) > 255:
        raise RwError("invalid_input", "A bounded stable operation ID is required")
    if not isinstance(message, dict) or message.get("kind") not in ("progress", "final"):
        raise RwError("invalid_input", "Conversation message kind must be progress or final")
    text = message.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 64000:
        raise RwError("invalid_input", "PR conversation text must contain 1-64000 characters")
    return text


def open_conversation(ctx, target, message, operation_id):
    owner, repo, number = _target(target)
    _message(message, operation_id)
    installation = github.identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
    current = github.call(ctx, f"/repos/{owner}/{repo}/pulls/{number}")
    canonical = github.repository(((current.get("base") or {}).get("repo") or {}).get("full_name"))
    owner, repo = canonical.split("/")
    head = github._sha((current.get("head") or {}).get("sha"))
    state = dict(installation=installation, owner=owner, repo=repo, number=number, headSha=head)
    result = publish(
        ctx,
        {"type": "pull-request", "key": f"{owner}/{repo}#{number}"},
        state,
        message,
        operation_id,
    )
    return {**result, "owner": owner, "repo": repo, "number": number}


def publish(ctx, subject, state, message, operation_id):
    text = _message(message, operation_id)
    if not isinstance(state, dict):
        raise RwError("invalid_input", "Conversation state is required")
    if not isinstance(subject, dict) or subject.get("type") != "pull-request":
        raise RwError("invalid_input", "Use a pull-request conversation subject")
    key = subject.get("key")
    parts = key.rsplit("#", 1) if isinstance(key, str) else []
    if len(parts) != 2:
        raise RwError("invalid_input", "Use an owner/repository#number conversation key")
    repo, number = github.repository(parts[0]), github.identifier(parts[1])
    owner, name = repo.split("/")
    installation = github.identifier(os.environ.get("GITHUB_INSTALLATION_ID"))
    identity = {"installation": installation, "owner": owner, "repo": name, "number": number}
    for field, value in identity.items():
        if field in state and state[field] != value:
            raise RwError(
                "permission_denied", "Conversation state belongs to another PR or installation"
            )
    if "headSha" in state:
        head = github._sha(state["headSha"])
    else:
        # Event-started conversations have no cached state. The installation token
        # authorizes this read; subsequent writes remain fenced to this observed head.
        current = github.call(ctx, f"/repos/{repo}/pulls/{number}")
        canonical = github.repository(
            ((current.get("base") or {}).get("repo") or {}).get("full_name")
        )
        if canonical.lower() != repo.lower():
            raise RwError("permission_denied", "Conversation key belongs to another repository")
        head = github._sha((current.get("head") or {}).get("sha"))
    state = {**state, **identity, "headSha": head}
    github._current_pr_head(ctx, repo, number, head)
    marker = "<!-- runwhen-pr-conversation:" + hashlib.sha256(key.encode()).hexdigest() + " -->"
    operation = (
        "<!-- runwhen-operation:" + hashlib.sha256(operation_id.encode()).hexdigest() + " -->"
    )
    body = text + "\n\n" + marker + "\n" + operation
    comments = []
    bot = github.identifier(os.environ.get("GITHUB_BOT_USER_ID"))
    for page in range(1, ctx.settings.max_status_pages + 1):
        values, headers = github.call(
            ctx, f"/repos/{repo}/issues/{number}/comments?per_page=100&page={page}", paginate=True
        )
        if not isinstance(values, list):
            raise RwError("internal", "GitHub comment inventory invalid")
        comments.extend(
            v
            for v in values
            if str((v.get("user") or {}).get("id")) == bot and marker in v.get("body", "")
        )
        if len(comments) > 1:
            raise RwError("invalid_input", "Duplicate conversation comments require reconciliation")
        if 'rel="next"' not in headers.get("link", ""):
            break
    else:
        raise RwError(
            "invalid_input", "Comment inventory exceeds bounded scan; reconcile before retry"
        )
    current = comments[0] if comments else None
    if current is not None and current.get("body") == body:
        comment = current
    else:
        path = (
            f"/repos/{repo}/issues/comments/{github.identifier(current['id'])}"
            if current
            else f"/repos/{repo}/issues/{number}/comments"
        )
        github._current_pr_head(ctx, repo, number, head)
        comment = github.call(
            ctx, path, method="PATCH" if current else "POST", body={"body": body}, write=True
        )
    if str((comment.get("user") or {}).get("id")) != bot:
        raise RwError("permission_denied", "Conversation comment belongs to another bot")
    external_id = "runwhen-conversation:" + hashlib.sha256((key + ":" + head).encode()).hexdigest()
    check = github._episode_check(ctx, repo, head, external_id)
    # A conversation reports delivery, not a code-quality verdict; a final report is neutral.
    check_body = github.check_body(
        "completed" if message["kind"] == "final" else "in_progress",
        "neutral" if message["kind"] == "final" else "",
        text,
    )
    check_body["output"]["text"] = operation
    matches = (
        check is not None
        and all(check.get(k) == v for k, v in check_body.items() if k != "output")
        and all((check.get("output") or {}).get(k) == v for k, v in check_body["output"].items())
    )
    if not matches:
        path = (
            f"/repos/{repo}/check-runs/{github.identifier(check['id'])}"
            if check
            else f"/repos/{repo}/check-runs"
        )
        if check is None:
            check_body.update(name=github.CHECK_NAME, head_sha=head, external_id=external_id)
        github._current_pr_head(ctx, repo, number, head)
        check = github.call(
            ctx, path, method="PATCH" if check else "POST", body=check_body, write=True
        )
    github._check_owned(check, head)
    return {
        "subject": {"type": "pull-request", "key": key},
        "state": dict(state),
        "objects": [
            github._object(comment, repo, number, "issue", "updated" if current else "created"),
            github._check_object(check, repo),
        ],
    }
