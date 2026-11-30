"""get-issue and poll-issues: the two reads the issue.changed trigger makes."""

from datetime import datetime, timedelta, timezone

from .errors import RwError
from .graphql import query
from .issues import ISSUE_FIELDS, envelope, issue_from_node

PAGE_SIZE = 100

GET_QUERY = "query($id: String!) { issue(id: $id) {" + ISSUE_FIELDS + "} }"

POLL_QUERY = (
    "query($cursor: DateTimeOrDuration!, $after: String) {"
    " viewer { id }"
    " issues(filter: {updatedAt: {gt: $cursor}}, orderBy: updatedAt, first: "
    + str(PAGE_SIZE)
    + ", after: $after) {"
    " nodes {" + ISSUE_FIELDS + " creator { id } history(first: 1) { nodes { actor { id } } } }"
    " pageInfo { hasNextPage endCursor } } }"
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
    return issue_from_node(node)


def _actor(node):
    """Who made the last change: the newest history entry's actor, else the creator."""
    history = ((node.get("history") or {}).get("nodes")) or []
    if history and (history[0].get("actor") or {}).get("id"):
        return history[0]["actor"]["id"]
    return (node.get("creator") or {}).get("id")


def poll_issues(ctx, cursor, max_pages):
    """(envelopes oldest first, next cursor). Linear orders newest first, so a run read from the
    newest page backwards. When maxPages cut it short the oldest issue read is not the oldest
    that changed: the cursor then stays just behind it, and the next run reads the rest again
    (a repeat has the same `version`)."""
    now = ctx.now()
    if not cursor:
        return [], _stamp(now)
    try:
        _moment(cursor)
    except ValueError:
        raise RwError("invalid_input", f"cursor must be an RFC 3339 timestamp, got {cursor!r}") from None

    nodes, viewer_id, after, more = [], None, None, False
    for _ in range(max_pages):
        data = query(ctx, POLL_QUERY, {"cursor": cursor, "after": after})
        viewer_id = (data.get("viewer") or {}).get("id")
        page = data.get("issues") or {}
        nodes.extend(page.get("nodes") or [])
        info = page.get("pageInfo") or {}
        more = bool(info.get("hasNextPage"))
        after = info.get("endCursor")
        if not more:
            break

    if not nodes:
        return [], cursor
    nodes.sort(key=lambda n: (_moment(n["updatedAt"]), n["id"]))
    events = [envelope(issue_from_node(n), _actor(n), viewer_id) for n in nodes]
    if more:
        behind = _moment(nodes[0]["updatedAt"]) - timedelta(milliseconds=1)
        return events, _stamp(behind)
    return events, nodes[-1]["updatedAt"]
