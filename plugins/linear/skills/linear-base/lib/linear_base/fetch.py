"""get-issue and poll-issues: the two reads the issue.changed trigger makes."""

from datetime import datetime, timezone

from .errors import RwError
from .graphql import query
from .issues import ISSUE_FIELDS, envelope, issue_from_node

PAGE_SIZE = 100

GET_QUERY = "query($id: String!) { issue(id: $id) {" + ISSUE_FIELDS + "} }"

POLL_QUERY = (
    "query($cursor: DateTimeOrDuration!, $before: String) {"
    " viewer { id }"
    " issues(filter: {updatedAt: {gt: $cursor}}, orderBy: updatedAt, last: "
    + str(PAGE_SIZE)
    + ", before: $before) {"
    " nodes {" + ISSUE_FIELDS + " creator { id } history(first: 1) { nodes { actor { id } } } }"
    " pageInfo { hasPreviousPage startCursor } } }"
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
