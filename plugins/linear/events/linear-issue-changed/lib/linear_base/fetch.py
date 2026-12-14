"""get-issue and poll-issues: the two reads the issue.changed trigger makes."""

import json
from datetime import datetime, timezone

from .errors import RwError
from .graphql import query
from .issues import ISSUE_FIELDS, envelope, issue_from_node, kind_of

PAGE_SIZE = 100
COMMENT_FIELDS = "id body createdAt updatedAt user { id name email }"

GET_QUERY = "query($id: String!) { issue(id: $id) {" + ISSUE_FIELDS + "} }"

POLL_QUERY = (
    "query($cursor: DateTimeOrDuration!, $before: String) {"
    " viewer { id organization { id } }"
    " issues(filter: {updatedAt: {gt: $cursor}}, orderBy: updatedAt, last: "
    + str(PAGE_SIZE)
    + ", before: $before) {"
    " nodes {"
    + ISSUE_FIELDS
    + " creator { id } history(first: 1) { nodes { createdAt actor { id } } }"
    " comments(first: 1, orderBy: updatedAt) { nodes { id createdAt updatedAt user { id } } } }"
    " pageInfo { hasPreviousPage startCursor } } }"
)


EVENT_QUERY = (
    "query($id: String!) { viewer { id organization { id } } issue(id: $id) {"
    + ISSUE_FIELDS
    + " creator { id } history(first: 1) { nodes { createdAt actor { id } } }"
    " comments(first: 1, orderBy: updatedAt) { nodes { id createdAt updatedAt user { id } } } } }"
)
COMMENT_EVENT_QUERY = (
    EVENT_QUERY.replace("query($id: String!)", "query($id: String!, $comment: String!)")[:-1]
    + " comment(id: $comment) { "
    + COMMENT_FIELDS
    + " issue { id } } }"
)

COMMENTS_QUERY = (
    "query($cursor: DateTimeOrDuration!, $before: String) {"
    " viewer { id organization { id } }"
    " comments(filter: {createdAt: {gt: $cursor}, issue: {null: false}},"
    " orderBy: createdAt, last: 100, before: $before) { nodes {"
    + COMMENT_FIELDS
    + " issue {"
    + ISSUE_FIELDS
    + "} }"
    " pageInfo { hasPreviousPage startCursor } } }"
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
    return issue_from_node(node)


def _viewer(data):
    viewer = data.get("viewer") or {}
    organization = (viewer.get("organization") or {}).get("id")
    if not isinstance(organization, str) or not organization or len(organization) > 128:
        raise RwError("internal", "Linear viewer has no organization identity")
    return viewer.get("id"), organization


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
        raise RwError(
            "invalid_input", f"cursor must be an RFC 3339 timestamp, got {cursor!r}"
        ) from None

    nodes, viewer_id, organization, before, more = [], None, None, None, False
    for _ in range(max_pages):
        data = query(ctx, POLL_QUERY, {"cursor": cursor, "before": before})
        viewer_id, organization = _viewer(data)
        page = data.get("issues") or {}
        nodes.extend(page.get("nodes") or [])
        info = page.get("pageInfo") or {}
        before = info.get("startCursor")
        more = bool(info.get("hasPreviousPage")) and bool(before)
        if not more:
            break

    # Comments have their own stream: adding one need not update its issue's timestamp.
    comments, comment_before, comment_more = [], None, False
    for _ in range(max_pages):
        data = query(ctx, COMMENTS_QUERY, {"cursor": cursor, "before": comment_before})
        viewer_id, organization = _viewer(data)
        page = data.get("comments") or {}
        comments.extend(page.get("nodes") or [])
        info = page.get("pageInfo") or {}
        comment_before = info.get("startCursor")
        comment_more = bool(info.get("hasPreviousPage")) and bool(comment_before)
        if not comment_more:
            break

    events = []
    for n in nodes:
        # The Comment callback owns a comment-only change; do not also emit an Issue turn.
        if not _comment_only(n):
            events.append(
                envelope(
                    issue_from_node(n),
                    _last_actor(n),
                    viewer_id,
                    version=n["updatedAt"],
                    organization=organization,
                )
            )
    for comment in comments:
        if isinstance(comment.get("issue"), dict) and not _edited(comment):
            events.append(
                _comment_event(
                    comment["issue"],
                    comment,
                    (comment.get("user") or {}).get("id"),
                    viewer_id,
                    organization,
                )
            )
    # A truncated stream bounds the shared timestamp cursor; do not skip newer timestamps.
    bounds = []
    if more and nodes:
        bounds.append(max(_moment(n["updatedAt"]) for n in nodes))
    if comment_more and comments:
        bounds.append(max(_moment(c["createdAt"]) for c in comments))
    if bounds:
        boundary = min(bounds)
        earlier = [e for e in events if _moment(e["version"]) < boundary]
        # Prefer holding the boundary's ties. If nothing can be emitted before it,
        # advance through that timestamp; ties may collapse, but must not stall the stream.
        events = earlier or [e for e in events if _moment(e["version"]) <= boundary]
    events.sort(
        key=lambda e: (
            _moment(e["version"]),
            e["subject"]["key"],
            e["payload"].get("message_id", ""),
        )
    )
    events = events[:500]
    if events:
        return events, events[-1]["version"]
    if bounds:
        return [], _stamp(min(bounds))
    return [], _stamp(now)


def _edited(comment):
    return bool(
        comment.get("createdAt") and _moment(comment["updatedAt"]) != _moment(comment["createdAt"])
    )


def _comment_only(node):
    comments = ((node.get("comments") or {}).get("nodes")) or []
    history = ((node.get("history") or {}).get("nodes")) or []
    if not comments:
        return False
    newest = max(_moment(c["updatedAt"]) for c in comments)
    # Equal history timestamps are ambiguous: preserve the issue change in that case.
    return newest == _moment(node["updatedAt"]) and all(
        _moment(h["createdAt"]) < newest for h in history
    )


def _comment_event(node, comment, actor, viewer, organization):
    issue = issue_from_node(node)
    issue.update(
        keyFields={"id": node["id"]},
        message_id=comment["id"],
        text=comment.get("body") or "",
        author=comment.get("user") or {},
        edited=_edited(comment),
    )
    return envelope(issue, actor, viewer, "updated", comment["updatedAt"], organization)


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


def _version(node):
    """Use the same source revision for poll and webhook, including comment-only activity."""
    version = node["updatedAt"]
    for comment in ((node.get("comments") or {}).get("nodes")) or []:
        if comment.get("updatedAt") and _moment(comment["updatedAt"]) > _moment(version):
            version = comment["updatedAt"]
    return version


def _reference(ref):
    if not isinstance(ref, str) or not ref or len(ref) > 512:
        raise RwError("invalid_input", "ref must be a bounded Linear occurrence reference")
    try:
        value = json.loads(ref)
    except ValueError:
        raise RwError("invalid_input", "ref must be a Linear occurrence reference") from None
    required = {"organization", "id", "actor", "action", "version"}
    if (
        not isinstance(value, dict)
        or not required <= value.keys()
        or value.keys() - required - {"comment"}
    ):
        raise RwError("invalid_input", "ref has invalid occurrence fields")
    for key in ("organization", "id", "version"):
        if not isinstance(value[key], str) or not value[key] or len(value[key]) > 128:
            raise RwError("invalid_input", f"ref has invalid {key}")
    actor = value["actor"]
    if actor is not None and (not isinstance(actor, str) or not actor or len(actor) > 128):
        raise RwError("invalid_input", "ref has invalid actor")
    if value["action"] not in ("create", "update", "remove"):
        raise RwError("invalid_input", "ref has invalid action")
    if "comment" in value and (
        not isinstance(value["comment"], str)
        or not value["comment"]
        or len(value["comment"]) > 128
        or value["action"] == "remove"
    ):
        raise RwError("invalid_input", "ref has invalid comment")
    version = value["version"]
    if value["action"] == "remove":
        if not version.startswith("deleted:"):
            raise RwError("invalid_input", "removal ref requires a deletion revision")
        version = version[len("deleted:") :]
    try:
        stamp = _moment(version)
        if stamp.tzinfo is None:
            raise ValueError("missing time zone")
    except (ValueError, TypeError):
        raise RwError("invalid_input", "ref has invalid source revision") from None
    return value


def get_issue_event(ctx, ref):
    """Bind a credentialed refetch to the authenticated source occurrence, including deletes."""
    occurrence = _reference(ref)
    deleting = occurrence["action"] == "remove"
    comment = occurrence.get("comment")
    variables = {"id": occurrence["id"], **({"comment": comment} if comment else {})}
    data = query(
        ctx,
        "query { viewer { id organization { id } } }"
        if deleting
        else COMMENT_EVENT_QUERY
        if comment
        else EVENT_QUERY,
        None if deleting else variables,
    )
    viewer_id, organization = _viewer(data)
    if organization != occurrence["organization"]:
        raise RwError("permission_denied", "Linear occurrence belongs to another organization")
    if deleting:
        result = {
            "subject": {"type": "issue", "key": occurrence["id"]},
            "kind": "deleted",
            "self": bool(occurrence["actor"]) and occurrence["actor"] == viewer_id,
            "version": occurrence["version"],
            "match": {},
            "payload": {
                "id": occurrence["id"],
                "identifier": "",
                "updatedAt": occurrence["version"][len("deleted:") :],
            },
        }
        if occurrence["actor"]:
            result["actor"] = {"authority": organization, "id": occurrence["actor"]}
        return [result]
    node = data.get("issue")
    if not isinstance(node, dict):
        raise RwError("not_found", f"no issue {occurrence['id']}")
    if node.get("id") != occurrence["id"] or (
        not comment and node["updatedAt"] != occurrence["version"]
    ):
        raise RwError("invalid_input", "Linear source revision changed before refetch")
    if comment:
        source = data.get("comment")
        if (
            not isinstance(source, dict)
            or source.get("id") != comment
            or (source.get("issue") or {}).get("id") != occurrence["id"]
            or source.get("updatedAt") != occurrence["version"]
        ):
            raise RwError("invalid_input", "Linear comment occurrence changed before refetch")
        if occurrence["action"] != "create" or _edited(source):
            return []
        return [_comment_event(node, source, occurrence["actor"], viewer_id, organization)]
    if _comment_only(node):
        return []
    issue = issue_from_node(node)
    kind = kind_of(issue)
    return [
        envelope(issue, occurrence["actor"], viewer_id, kind, occurrence["version"], organization)
    ]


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
