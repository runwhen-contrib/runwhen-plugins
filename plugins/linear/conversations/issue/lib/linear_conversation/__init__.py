"""Harness-owned comments on an existing Linear issue."""

import hashlib
import json
import uuid

from .errors import RwError
from .graphql import query

MAX_TEXT = 10000
BINDING = (
    "query($id: String!) { viewer { id organization { id } }"
    " issue(id: $id) { id identifier title url } }"
)
COMMENT = "query($id: String!) { comment(id: $id) { id body url user { id } issue { id } } }"
CREATE = (
    "mutation($input: CommentCreateInput!) { commentCreate(input: $input) {"
    " success comment { id body url user { id } issue { id } } } }"
)


def identifier(value):
    try:
        valid = isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        valid = False
    if not valid:
        raise RwError("invalid_input", "Use an immutable Linear issue UUID")
    return value


def comment_id(organization, issue, operation):
    # Linear's public CommentCreateInput accepts an optional UUID v4 id.
    # https://github.com/linear/linear/blob/master/packages/sdk/src/schema.graphql
    seed = json.dumps([organization, issue, operation], separators=(",", ":"))
    return str(uuid.UUID(bytes=hashlib.sha256(seed.encode()).digest()[:16], version=4))


def body(message):
    if not isinstance(message, dict) or message.get("kind") not in ("progress", "final"):
        raise RwError("invalid_input", "A progress or final message is required")
    text = message.get("summary") if message.get("kind") == "final" else None
    text = text or message.get("text")
    if not isinstance(text, str) or not text.strip():
        raise RwError("invalid_input", "A non-empty message is required")
    link = (message.get("links") or {}).get("continue")
    suffix = f"\n\n[Continue in RunWhen]({link})" if link else ""
    available = MAX_TEXT - len(suffix)
    if available < 1:
        raise RwError("invalid_input", "The Continue link exceeds the comment limit")
    if len(text) > available:
        text = text[: max(0, available - 3)] + "..."[:available]
    return text + suffix


def checked_comment(comment, id, issue, viewer):
    if (
        not isinstance(comment, dict)
        or comment.get("id") != id
        or (comment.get("issue") or {}).get("id") != issue
        or (comment.get("user") or {}).get("id") != viewer
    ):
        raise RwError("invalid_input", "operationId has conflicting comment identity or ownership")
    return comment


def deliver(ctx, issue, state, message, operation, parent=None):
    if not isinstance(operation, str) or not operation or len(operation) > 512:
        raise RwError("invalid_input", "A bounded stable operationId is required")
    text = body(message)
    binding = query(ctx, BINDING, {"id": issue})
    record = binding.get("issue")
    viewer = binding.get("viewer") or {}
    organization = (viewer.get("organization") or {}).get("id")
    if not isinstance(record, dict) or record.get("id") != issue:
        raise RwError("not_found", "The issue is not available on this connection")
    if not viewer.get("id") or not organization:
        raise RwError("permission_denied", "The connection's identity could not be verified")
    if "organization_id" in state and state["organization_id"] != organization:
        raise RwError("permission_denied", "Conversation state differs from this connection")
    id = comment_id(organization, issue, operation)
    try:
        existing = query(ctx, COMMENT, {"id": id}).get("comment")
    except RwError as exc:
        if exc.code != "not_found":
            raise
        existing = None
    if existing is not None:
        comment = checked_comment(existing, id, issue, viewer["id"])
    else:
        inputs = {"id": id, "issueId": issue, "body": text}
        if parent:
            inputs["parentId"] = parent
        result = query(ctx, CREATE, {"input": inputs})
        result = result.get("commentCreate") or {}
        if not result.get("success"):
            raise RwError(
                "internal", "Linear did not confirm the comment; retry the same operation"
            )
        comment = checked_comment(result.get("comment"), id, issue, viewer["id"])
    obj = {
        "kind": "linear/comment",
        "id": id,
        "title": " ".join(text.split())[:60],
        "action": "created",
    }
    if comment.get("url"):
        obj["url"] = comment["url"]
    return {
        "keyFields": {"id": issue},
        "state": {"issue_id": issue, "organization_id": organization},
        "objects": [obj],
    }


def open_conversation(ctx, target, message, operation):
    return deliver(ctx, identifier(target.get("issue_id")), {}, message, operation)


def post_conversation(ctx, subject, state, message, operation):
    issue = identifier(subject.get("key"))
    if subject.get("type") != "issue" or ("issue_id" in state and state["issue_id"] != issue):
        raise RwError("permission_denied", "Conversation subject differs from its saved state")
    return deliver(ctx, issue, state, message, operation)


def reply_conversation(ctx, subject, state, message, operation, in_reply_to):
    issue = identifier(subject.get("key"))
    if subject.get("type") != "issue" or ("issue_id" in state and state["issue_id"] != issue):
        raise RwError("permission_denied", "Conversation subject differs from its saved state")
    parent = identifier(in_reply_to)
    comment = query(ctx, COMMENT, {"id": parent}).get("comment")
    if not isinstance(comment, dict) or (comment.get("issue") or {}).get("id") != issue:
        raise RwError("permission_denied", "Reply parent belongs to another issue")
    return deliver(ctx, issue, state, message, operation, parent=parent)
