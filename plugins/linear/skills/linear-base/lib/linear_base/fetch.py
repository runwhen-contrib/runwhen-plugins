"""get-issue (an agent's read of one issue) and poll-issues, the issue.changed trigger's read."""

from datetime import datetime, timezone

from .errors import RwError
from .graphql import query
from .issues import (
    COMMENTS_FIELDS,
    DETAIL_FIELDS,
    ISSUE_FIELDS,
    envelope,
    issue_detail_from_node,
    issue_from_node,
    kind_of,
)

PAGE_SIZE = 100

# get-issue reads the body and the latest comments as well (the agent's read, not the trigger's).
GET_QUERY = (
    "query($id: String!) { issue(id: $id) {"
    + ISSUE_FIELDS
    + DETAIL_FIELDS
    + COMMENTS_FIELDS
    + " } }"
)

POLL_QUERY = (
    "query($cursor: DateTimeOrDuration!, $before: String) {"
    " viewer { id }"
    " issues(filter: {updatedAt: {gt: $cursor}}, orderBy: updatedAt, last: "
    + str(PAGE_SIZE)
    + ", before: $before) {"
    " nodes {" + ISSUE_FIELDS + " creator { id } history(first: 1) { nodes { actor { id } } } }"
    " pageInfo { hasPreviousPage startCursor } } }"
)


EVENT_QUERY = (
    "query($id: String!) { viewer { id } issue(id: $id) {"
    + ISSUE_FIELDS
    + " creator { id } history(first: 1) { nodes { createdAt actor { id } } }"
    " comments(first: 1) { nodes { updatedAt user { id } } } } }"
)
TEAMS_QUERY = (
    "query($after: String) { teams(first: "
    + str(PAGE_SIZE)
    + ", after: $after) { nodes { key } pageInfo { hasNextPage endCursor } } }"
)


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + (
        f"{moment.microsecond // 1000:03d}Z"
    )


def _moment(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def get_issue(ctx, id):
    if not isinstance(id, str) or not id.strip():
        raise RwError("invalid_input", "id must be an issue id or identifier")
    node = query(ctx, GET_QUERY, {"id": id.strip()}).get("issue")
    if not isinstance(node, dict):
        raise RwError("not_found", f"no issue {id.strip()}")
    return issue_detail_from_node(node)


def _actor(node):
    """Who made the last change: the newest history entry's actor, else the creator."""
    history = ((node.get("history") or {}).get("nodes")) or []
    if history and (history[0].get("actor") or {}).get("id"):
        return history[0]["actor"]["id"]
    return (node.get("creator") or {}).get("id")


def poll_issues(ctx, cursor, max_pages):
    """(envelopes oldest first, next cursor). `orderBy: updatedAt` lists newest first, so the
    run pages from the oldest end (`last` / `before`): page 1 is the oldest 100 changes, each
    next page is newer. The next cursor is the newest `updatedAt` emitted, so when maxPages cuts
    the run short everything unread is newer than the cursor and the next run reads it. Issues
    that share the newest `updatedAt` read may continue on the unread page, so a cut run holds
    them back for the next run (unless every issue read shares it)."""
    now = ctx.now()
    if not cursor:
        return [], _stamp(now)
    try:
        _moment(cursor)
    except ValueError:
        raise RwError("invalid_input", f"cursor must be an RFC 3339 timestamp, got {cursor!r}") from None

    nodes, viewer_id, before, more = [], None, None, False
    for _ in range(max_pages):
        data = query(ctx, POLL_QUERY, {"cursor": cursor, "before": before})
        viewer_id = (data.get("viewer") or {}).get("id")
        page = data.get("issues") or {}
        nodes.extend(page.get("nodes") or [])
        info = page.get("pageInfo") or {}
        before = info.get("startCursor")
        more = bool(info.get("hasPreviousPage")) and bool(before)
        if not more:
            break

    if not nodes:
        return [], cursor
    nodes.sort(key=lambda n: (_moment(n["updatedAt"]), n["id"]))
    if more:
        newest = _moment(nodes[-1]["updatedAt"])
        older = [n for n in nodes if _moment(n["updatedAt"]) < newest]
        nodes = older or nodes
    events = [envelope(issue_from_node(n), _actor(n), viewer_id) for n in nodes]
    return events, nodes[-1]["updatedAt"]


def _later(left, right):
    return left if right is None or (left is not None and left[0] >= right[0]) else right


def _last_actor(node):
    """Who made the newest activity the API hands back in one cheap call: the newest history
    entry (its actor, at createdAt) or the newest comment (its author, at updatedAt), whichever is
    later; with neither, the issue's creator. A comment-only change does not always
    show in history, so the comment is read too."""
    found = None
    for entry in ((node.get("history") or {}).get("nodes")) or []:
        if (entry.get("actor") or {}).get("id") and entry.get("createdAt"):
            found = _later((_moment(entry["createdAt"]), entry["actor"]["id"]), found)
    for comment in ((node.get("comments") or {}).get("nodes")) or []:
        if comment.get("updatedAt"):
            found = _later(
                (_moment(comment["updatedAt"]), (comment.get("user") or {}).get("id")), found
            )
    return found[1] if found else (node.get("creator") or {}).get("id")


def get_issue_event(ctx, id):
    """The webhook's refetch: one issue as one envelope. `kind` is closed or updated (the webhook
    does not say whether the issue is new). `self` compares the viewer with _last_actor. `version`
    is the issue's updatedAt, or the newest comment's updatedAt when that is later, so a new
    comment is a new version even where it leaves the issue's own updatedAt alone."""
    if not isinstance(id, str) or not id.strip():
        raise RwError("invalid_input", "id must be an issue id or identifier")
    data = query(ctx, EVENT_QUERY, {"id": id.strip()})
    node = data.get("issue")
    if not isinstance(node, dict):
        raise RwError("not_found", f"no issue {id.strip()}")
    issue = issue_from_node(node)
    actor = _last_actor(node)
    version = issue["updatedAt"]
    for comment in ((node.get("comments") or {}).get("nodes")) or []:
        if comment.get("updatedAt") and _moment(comment["updatedAt"]) > _moment(version):
            version = comment["updatedAt"]
    kind = "closed" if kind_of(issue) == "closed" else "updated"
    viewer_id = (data.get("viewer") or {}).get("id")
    return [envelope(issue, actor, viewer_id, kind, version)]


def list_teams(ctx, max_pages):
    """The team keys, alphabetically."""
    keys, after = [], None
    for _ in range(max_pages):
        page = query(ctx, TEAMS_QUERY, {"after": after}).get("teams") or {}
        keys.extend(n["key"] for n in page.get("nodes") or [] if n.get("key"))
        info = page.get("pageInfo") or {}
        after = info.get("endCursor")
        if not (info.get("hasNextPage") and after):
            break
    return sorted(set(keys))
