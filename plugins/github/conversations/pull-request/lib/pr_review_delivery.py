"""Harness-only inline reviews and owned-thread replies with recorded reconciliation."""

import os

import github_conversation_api as github
from pr_conversation import (
    author_identity,
    current_pr,
    inventory,
    marker,
    message_text,
    owned_match,
    subject_identity,
)
from runwhen_capability.rwerrors import RwError


def publish_review(ctx, subject, revision, body, findings, operation_id, author=None):
    message_text({"text": body, "kind": "final"}, operation_id)
    author_id, _ = author_identity(author)
    repo, number, _ = subject_identity(subject, {})
    revision = github._sha(revision)
    if not isinstance(findings, list) or len(findings) > 100:
        raise RwError("invalid_input", "A review supports at most 100 inline findings")
    review_marker = marker("review", subject["key"] + ":" + author_id + ":" + operation_id)
    comments, ids = [], set()
    for finding in findings:
        if not isinstance(finding, dict):
            raise RwError("invalid_input", "Inline finding must be an object")
        fid, path, line, text = (finding.get(k) for k in ("id", "path", "line", "body"))
        if not isinstance(fid, str) or not fid or len(fid) > 255 or fid in ids:
            raise RwError("invalid_input", "Inline finding IDs must be unique bounded strings")
        if (
            not isinstance(path, str)
            or not path
            or len(path) > 1024
            or path.startswith("/")
            or ".." in path.split("/")
        ):
            raise RwError("invalid_input", "Inline finding needs a repository-relative path")
        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            raise RwError("invalid_input", "Inline finding needs a positive line")
        if not isinstance(text, str) or not text.strip() or len(text) > 60000:
            raise RwError("invalid_input", "Inline finding needs bounded text")
        side = finding.get("side", "RIGHT")
        if side not in ("LEFT", "RIGHT"):
            raise RwError("invalid_input", "Inline finding side must be LEFT or RIGHT")
        ids.add(fid)
        token = marker("finding", subject["key"] + ":" + author_id + ":" + operation_id + ":" + fid)
        comments.append({"path": path, "line": line, "side": side, "body": text + "\n\n" + token})
    reviews = inventory(ctx, f"/repos/{repo}/pulls/{number}/reviews", "max_status_pages")
    review = owned_match(reviews, review_marker)
    if review is None:
        current = current_pr(ctx, repo, number)
        if (
            current.get("state") != "open"
            or current.get("locked")
            or current["head"]["sha"] != revision
        ):
            raise RwError("invalid_input", "PR is closed, locked or has a newer revision")
        review_body = body + "\n\n" + review_marker
        if len(review_body) > 65536:
            raise RwError("invalid_input", "Review body exceeds GitHub's comment limit")
        review = github.call(
            ctx,
            f"/repos/{repo}/pulls/{number}/reviews",
            method="POST",
            body={
                "commit_id": revision,
                "event": "COMMENT",
                "body": review_body,
                "comments": comments,
            },
            write=True,
        )
    if review.get("commit_id") != revision:
        raise RwError("permission_denied", "Review marker belongs to another revision")
    review_id = github.identifier(review.get("id"))
    bot = github.identifier(os.environ.get("GITHUB_BOT_USER_ID"))
    if str((review.get("user") or {}).get("id")) != bot:
        raise RwError("permission_denied", "Review belongs to another bot")
    recorded = (
        inventory(
            ctx, f"/repos/{repo}/pulls/{number}/reviews/{review_id}/comments", "max_status_pages"
        )
        if comments
        else []
    )
    objects, mapping = [], []
    for finding, sent in zip(findings, comments, strict=True):
        token = sent["body"].split("\n\n")[-1]
        comment = owned_match(recorded, token)
        if comment is None:
            raise RwError(
                "internal", "Published finding is missing its comment ID; reconcile before retry"
            )
        obj = github._object(comment, repo, number, "review")
        objects.append(obj)
        mapping.append(
            {
                "id": finding["id"],
                "commentId": github.identifier(comment["id"]),
                "objectId": obj["id"],
            }
        )
    return {"reviewId": review_id, "findings": mapping, "objects": objects}


def reply_threads(ctx, subject, replies, operation_id):
    message_text({"text": "Replies", "kind": "final"}, operation_id)
    repo, number, _ = subject_identity(subject, {})
    if not isinstance(replies, list) or len(replies) > 100:
        raise RwError("invalid_input", "A reply delivery supports at most 100 threads")
    comments = inventory(ctx, f"/repos/{repo}/pulls/{number}/comments", "max_status_pages")
    bot = github.identifier(os.environ.get("GITHUB_BOT_USER_ID"))
    prepared, roots = [], set()
    for reply in replies:
        if not isinstance(reply, dict):
            raise RwError("invalid_input", "Thread reply must be an object")
        root = github.identifier(reply.get("commentId"))
        if root in roots:
            raise RwError("invalid_input", "A delivery may reply to each thread once")
        roots.add(root)
        text = reply.get("text")
        github._body(text)
        target = github.call(ctx, f"/repos/{repo}/pulls/comments/{root}")
        if (
            str((target.get("user") or {}).get("id")) != bot
            or target.get("in_reply_to_id")
            or target.get("pull_request_url") != github.API + f"/repos/{repo}/pulls/{number}"
            or "<!-- runwhen-finding:" not in (target.get("body") or "")
        ):
            raise RwError(
                "permission_denied", "Replies may target only RunWhen's own finding threads"
            )
        token = marker("reply", subject["key"] + ":" + operation_id + ":" + root)
        body = text + "\n\n" + token
        github._body(body)
        existing = owned_match(comments, token)
        if existing is not None and str(existing.get("in_reply_to_id")) != root:
            raise RwError("permission_denied", "Reply marker belongs to another thread")
        prepared.append((root, body, existing))
    objects = []
    for root, body, existing in prepared:
        if existing is None:
            existing = github.call(
                ctx,
                f"/repos/{repo}/pulls/{number}/comments/{root}/replies",
                method="POST",
                body={"body": body},
                write=True,
            )
        if str((existing.get("user") or {}).get("id")) != bot:
            raise RwError("permission_denied", "Reply belongs to another bot")
        objects.append(github._object(existing, repo, number, "review"))
    return {"objects": objects}
