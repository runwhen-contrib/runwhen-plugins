"""The issue fields the platform reads, and the D144 envelope built from one."""

from datetime import datetime

ISSUE_FIELDS = """
  id identifier title url priority createdAt updatedAt
  state { name type }
  team { key name }
  assignee { id name email }
  labels { nodes { name } }
"""

CLOSED_STATES = ("completed", "canceled")
# An issue whose createdAt and updatedAt are this close is the creation itself, not a later edit.
CREATED_WINDOW_SECONDS = 2.0


def _time(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def issue_from_node(node):
    """The issue as get-issue returns it and poll-issues carries it as payload."""
    labels = ((node.get("labels") or {}).get("nodes")) or []
    return {
        "id": node["id"],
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


def envelope(
    issue, actor_id, viewer_id, kind=None, version=None, organization=None, message_id=None
):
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
        "payload": {**issue, **({"message_id": message_id} if message_id else {})},
    }

    if actor_id and organization:
        result["actor"] = {"authority": organization, "id": actor_id}
    return result
