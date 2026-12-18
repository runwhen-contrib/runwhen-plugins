"""The issue fields the platform reads, and the D144 envelope built from one."""

from datetime import datetime

ISSUE_FIELDS = """
  id identifier title url priority createdAt updatedAt
  state { name type }
  team { key name }
  assignee { id name email }
  labels { nodes { name } }
"""

# What the reads an agent makes (get-issue, list-issues, search-issues) add to ISSUE_FIELDS: the
# body (Markdown) and when the issue was completed or canceled; get-issue also reads the latest
# comments. issue.changed envelopes keep ISSUE_FIELDS only: poll-issues emits up to 500 of them in
# one output, and the agent reads the body with get-issue when it is woken.
DETAIL_FIELDS = " description completedAt canceledAt"
COMMENT_COUNT = 5
COMMENTS_FIELDS = (
    " comments(first: "
    + str(COMMENT_COUNT)
    + ", orderBy: createdAt) { nodes { id body createdAt user { id name email } }"
    " pageInfo { hasNextPage } }"
)
DESCRIPTION_LIMIT = 16000  # characters of the description get-issue returns
COMMENT_LIMIT = 4000  # characters of each comment body get-issue returns
SNIPPET_LIMIT = 300  # characters of a list or search row's descriptionSnippet

# A closed event's `resolution`, which RunWhen's learning runs read as the case's reference answer:
# the state name and the newest comment a person wrote. poll-issues returns up to 500 envelopes in
# one output capped at 256 KiB, so only closed events carry it, a run reads comments for at most
# RESOLUTION_ISSUES of them (their RESOLUTION_SCAN newest comments, in one query), and the comment is
# cut to RESOLUTION_COMMENT_LIMIT characters: at most about 50 KB more per run.
RESOLUTION_ISSUES = 50
RESOLUTION_SCAN = 10
RESOLUTION_COMMENT_LIMIT = 1000

CLOSED_STATES = ("completed", "canceled")
# An issue whose createdAt and updatedAt are this close is the creation itself, not a later edit.
CREATED_WINDOW_SECONDS = 2.0


def _time(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def issue_from_node(node):
    """The issue as issue.changed carries it as payload; get-issue and the list rows add to it."""
    labels = ((node.get("labels") or {}).get("nodes")) or []
    return {
        "id": node["id"],
        "keyFields": {"id": node["id"]},
        "identifier": node.get("identifier") or "",
        "title": node.get("title") or "",
        "url": node.get("url"),
        "priority": node.get("priority"),
        "createdAt": node.get("createdAt") or node["updatedAt"],
        "updatedAt": node["updatedAt"],
        "state": node.get("state"),
        "team": node.get("team"),
        "assignee": node.get("assignee"),
        "labels": [label["name"] for label in labels if label.get("name")],
    }


def clip(text, limit):
    """(text, truncated): `text` (None is "") cut to at most `limit` characters. A cut ends at the
    last line break or space in the final fifth when there is one, so it does not split a word."""
    text = text or ""
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    edge = max(cut.rfind("\n"), cut.rfind(" "))
    if edge >= limit * 4 // 5:
        cut = cut[:edge]
    return cut.rstrip(), True


def snippet(text, limit=SNIPPET_LIMIT):
    """The start of a description on one line: whitespace collapsed, at most `limit` characters,
    cut at a word and ended with an ellipsis when there is more."""
    flat = " ".join((text or "").split())
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip() + "…"


def issue_detail_from_node(node):
    """The issue as get-issue returns it: issue_from_node, plus the description (Markdown, cut to
    DESCRIPTION_LIMIT), completedAt, canceledAt and the latest COMMENT_COUNT comments, oldest
    first. moreComments says older comments exist beyond these."""
    issue = issue_from_node(node)
    description, cut = clip(node.get("description"), DESCRIPTION_LIMIT)
    page = node.get("comments") or {}
    comments = []
    for comment in page.get("nodes") or []:
        body, body_cut = clip(comment.get("body"), COMMENT_LIMIT)
        comments.append(
            {
                "id": comment.get("id"),
                "author": comment.get("user"),
                "createdAt": comment.get("createdAt"),
                "body": body,
                "bodyTruncated": body_cut,
            }
        )
    comments.sort(key=lambda c: c["createdAt"] or "")
    issue.update(
        description=description,
        descriptionTruncated=cut,
        completedAt=node.get("completedAt"),
        canceledAt=node.get("canceledAt"),
        comments=comments,
        moreComments=bool((page.get("pageInfo") or {}).get("hasNextPage")),
    )
    return issue


def kind_of(issue):
    """closed when the state is completed or canceled, else created when the issue has not
    changed since it was created, else updated."""
    state = issue.get("state") or {}
    if state.get("type") in CLOSED_STATES:
        return "closed"
    try:
        gap = abs((_time(issue["updatedAt"]) - _time(issue["createdAt"])).total_seconds())
    except (ValueError, KeyError):
        return "updated"
    return "created" if gap < CREATED_WINDOW_SECONDS else "updated"


def resolution(state, comments, viewer_id):
    """A closed issue's `resolution`: `State: <name>`, then `Comment: <body>` for the newest of
    `comments` that a person other than the connection's own user (`viewer_id`, whom RunWhen's agent
    posts as) wrote, cut at a word to RESOLUTION_COMMENT_LIMIT characters and ended with an
    ellipsis when cut. An integration's comment has no user and is skipped."""
    state = state or {}
    lines = [f"State: {state.get('name') or state.get('type') or ''}"]
    human = [
        c
        for c in comments or []
        if isinstance(c, dict)
        and (c.get("user") or {}).get("id")
        and c["user"]["id"] != viewer_id
        and (c.get("body") or "").strip()
    ]
    if human:
        newest = max(human, key=lambda c: c.get("createdAt") or "")
        body, cut = clip(newest["body"].strip(), RESOLUTION_COMMENT_LIMIT)
        lines.append("Comment: " + body + ("…" if cut else ""))
    return "\n".join(lines)


def envelope(issue, actor_id, viewer_id, kind=None, version=None, organization=None):
    """A D144 envelope. `self` is true when the key's own user made the last change. `kind` and
    `version` default to the poll's: kind_of(issue) and the issue's updatedAt."""
    state = issue.get("state") or {}
    team = issue.get("team") or {}
    assignee = issue.get("assignee") or {}
    subject = {
        "type": "issue",
        "key": issue["id"],
        "external_id": issue["identifier"],
        "title": issue["title"][:512],
    }
    if state.get("name"):
        subject["state"] = state["name"]
    # rw.events.v1 match values are scalars or lists: a field the issue lacks is left out.
    match = {"labels": issue["labels"]}
    if team.get("key"):
        match["teamKey"] = team["key"]
    if assignee.get("email"):
        match["assigneeEmail"] = assignee["email"]
    if issue.get("priority") is not None:
        match["priority"] = issue["priority"]
    result = {
        "subject": subject,
        "kind": kind or kind_of(issue),
        "self": bool(actor_id) and actor_id == viewer_id,
        "version": version or issue["updatedAt"],
        "match": match,
        "payload": issue,
    }

    if actor_id and organization:
        result["actor"] = {"authority": organization, "id": actor_id}
    return result
