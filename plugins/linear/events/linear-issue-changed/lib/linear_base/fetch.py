"""get-issue and poll-issues: the two reads the issue.changed trigger makes."""

import json
from datetime import datetime, timezone

from .errors import RwError
from .graphql import query
from .issues import ISSUE_FIELDS, envelope, issue_from_node, kind_of

PAGE_SIZE = 100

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
    " comments(first: 1, orderBy: updatedAt) { nodes { id updatedAt user { id } } } }"
    " pageInfo { hasPreviousPage startCursor } } }"
)


EVENT_QUERY = (
    "query($id: String!) { viewer { id organization { id } } issue(id: $id) {"
    + ISSUE_FIELDS
    + " creator { id } history(first: 1) { nodes { createdAt actor { id } } }"
    " comments(first: 1, orderBy: updatedAt) { nodes { id updatedAt user { id } } } } }"
)
COMMENT_EVENT_QUERY = (
    EVENT_QUERY.replace("query($id: String!)", "query($id: String!, $comment: String!)")[:-1]
    + " comment(id: $comment) { id updatedAt user { id } issue { id } } }"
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

    if not nodes:
        return [], cursor
    nodes.sort(key=lambda n: (_moment(n["updatedAt"]), n["id"]))
    if more:
        newest = _moment(nodes[-1]["updatedAt"])
        older = [n for n in nodes if _moment(n["updatedAt"]) < newest]
        nodes = older or nodes
    events = [
        envelope(
            issue_from_node(n),
            _last_actor(n),
            viewer_id,
            version=_version(n),
            organization=organization,
            message_id=_message_id(n),
        )
        for n in nodes
    ]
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


def _version(node):
    """Use the same source revision for poll and webhook, including comment-only activity."""
    version = node["updatedAt"]
    for comment in ((node.get("comments") or {}).get("nodes")) or []:
        if comment.get("updatedAt") and _moment(comment["updatedAt"]) > _moment(version):
            version = comment["updatedAt"]
    return version


def _message_id(node):
    """A comment identity only when that comment is the latest observed issue activity."""
    latest = _moment(_version(node))
    for entry in ((node.get("history") or {}).get("nodes")) or []:
        if entry.get("createdAt") and _moment(entry["createdAt"]) > latest:
            return None
    for comment in ((node.get("comments") or {}).get("nodes")) or []:
        if comment.get("updatedAt") and _moment(comment["updatedAt"]) == latest:
            return comment.get("id")
    return None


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
    if node.get("id") != occurrence["id"] or _version(node) != occurrence["version"]:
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
    issue = issue_from_node(node)
    kind = "updated" if "comment" in occurrence else kind_of(issue)
    return [
        envelope(
            issue,
            occurrence["actor"],
            viewer_id,
            kind,
            occurrence["version"],
            organization,
            message_id=comment,
        )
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
