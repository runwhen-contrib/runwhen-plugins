"""add-comment, update-comment and set-issue-state: the writes, and the objects they report (D147)."""

from .errors import RwError
from .graphql import query

TITLE_LIMIT = 60

COMMENT_CREATE = (
    "mutation($issueId: String!, $body: String!) {"
    " commentCreate(input: {issueId: $issueId, body: $body}) { success comment { id url body } } }"
)
COMMENT_UPDATE = (
    "mutation($id: String!, $body: String!) {"
    " commentUpdate(id: $id, input: {body: $body}) { success comment { id url body } } }"
)
STATES_QUERY = (
    "query($id: String!) { issue(id: $id) { id title url"
    " team { states { nodes { id name type } } } } }"
)
ISSUE_UPDATE = (
    "mutation($id: String!, $stateId: String!) {"
    " issueUpdate(id: $id, input: {stateId: $stateId}) {"
    " success issue { id title url state { name type } } } }"
)
CLOSED_STATES = ("completed", "canceled")


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise RwError("invalid_input", f"{name} must be a non-empty string")
    return value


def _comment_object(data, field, action):
    result = data.get(field) or {}
    comment = result.get("comment")
    if not result.get("success") or not isinstance(comment, dict) or not comment.get("id"):
        raise RwError("internal", f"Linear did not confirm the comment ({field})")
    out = {
        "kind": "linear/comment",
        "id": comment["id"],
        "title": " ".join((comment.get("body") or "").split())[:TITLE_LIMIT],
        "action": action,
    }
    if comment.get("url"):
        out["url"] = comment["url"]
    return [out]


def add_comment(ctx, issue_id, body):
    _text(issue_id, "issueId")
    _text(body, "body")
    data = query(ctx, COMMENT_CREATE, {"issueId": issue_id.strip(), "body": body})
    return _comment_object(data, "commentCreate", "created")


def update_comment(ctx, comment_id, body):
    _text(comment_id, "commentId")
    _text(body, "body")
    data = query(ctx, COMMENT_UPDATE, {"id": comment_id.strip(), "body": body})
    return _comment_object(data, "commentUpdate", "updated")


def set_issue_state(ctx, issue_id, state):
    """Look the state up by name (case-insensitive) among the issue's team's states, then set it.
    An unknown name is invalid_input and lists the team's states."""
    _text(issue_id, "issueId")
    _text(state, "state")
    found = query(ctx, STATES_QUERY, {"id": issue_id.strip()}).get("issue")
    if not isinstance(found, dict):
        raise RwError("not_found", f"no issue {issue_id.strip()}")
    states = (((found.get("team") or {}).get("states") or {}).get("nodes")) or []
    wanted = state.strip().lower()
    match = next((s for s in states if (s.get("name") or "").lower() == wanted), None)
    if not match:
        names = ", ".join(s["name"] for s in states if s.get("name")) or "none"
        raise RwError("invalid_input", f"the team has no state {state.strip()!r}; its states: {names}")
    result = query(ctx, ISSUE_UPDATE, {"id": found["id"], "stateId": match["id"]}).get("issueUpdate") or {}
    issue = result.get("issue")
    if not result.get("success") or not isinstance(issue, dict):
        raise RwError("internal", "Linear did not confirm the state change")
    now = issue.get("state") or {}
    out = {
        "kind": "linear/issue",
        "id": issue["id"],
        "title": issue.get("title") or "",
        "action": "closed" if now.get("type") in CLOSED_STATES else "updated",
    }
    if issue.get("url"):
        out["url"] = issue["url"]
    if now.get("name"):
        out["state"] = now["name"]
    return [out]
