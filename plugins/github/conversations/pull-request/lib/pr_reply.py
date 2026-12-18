"""Reply to a verified review comment; issue comments use the PR report."""

import os

from pr_conversation import (
    github,
    inventory,
    marker,
    message_text,
    owned_match,
    publish,
    subject_identity,
)
from runwhen_capability import RwError


def reply_conversation(ctx, subject, state, message, operation_id, in_reply_to):
    repo, number, _ = subject_identity(subject, state)
    comment_id = github.identifier(in_reply_to)
    text = message_text(message, operation_id)
    try:
        target = github.call(ctx, f"/repos/{repo}/pulls/comments/{comment_id}")
    except RwError as exc:
        if exc.code != "not_found":
            raise
        target = github.call(ctx, f"/repos/{repo}/issues/comments/{comment_id}")
        if target.get("issue_url") != github.API + f"/repos/{repo}/issues/{number}":
            raise RwError("permission_denied", "Reply comment belongs to another pull request")
        return publish(ctx, subject, state, message, operation_id)
    if target.get("pull_request_url") != github.API + f"/repos/{repo}/pulls/{number}":
        raise RwError("permission_denied", "Reply comment belongs to another pull request")
    root = github.identifier(str(target.get("in_reply_to_id") or comment_id))
    token = marker("reply", subject["key"], operation_id, root)
    body = text + "\n\n" + token
    github._body(body)
    comments = inventory(ctx, f"/repos/{repo}/pulls/{number}/comments", "max_status_pages")
    existing = owned_match(comments, token)
    if existing is not None and str(existing.get("in_reply_to_id")) != root:
        raise RwError("permission_denied", "Reply marker belongs to another thread")
    if existing is None:
        existing = github.call(
            ctx,
            f"/repos/{repo}/pulls/{number}/comments/{root}/replies",
            method="POST",
            body={"body": body},
            write=True,
        )
    if str((existing.get("user") or {}).get("id")) != github.identifier(
        os.environ.get("GITHUB_BOT_USER_ID")
    ):
        raise RwError("permission_denied", "Reply belongs to another bot")
    return {"objects": [github._object(existing, repo, number, "review")]}
