"""list-issues and search-issues: the agent-facing reads that find issues without knowing an id."""

import re

from .errors import RwError
from .graphql import query
from .issues import DETAIL_FIELDS, ISSUE_FIELDS, issue_from_node, snippet

LIST_DEFAULT, LIST_MAX = 20, 100
SEARCH_DEFAULT, SEARCH_MAX = 20, 50

STATE_TYPES = ("triage", "backlog", "unstarted", "started", "completed", "canceled")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_DURATION = re.compile(r"^(\d+)\s*([hdw])$", re.IGNORECASE)
_UNITS = {"h": "T{n}H", "d": "{n}D", "w": "{n}W"}

LIST_QUERY = (
    "query($filter: IssueFilter, $first: Int!) {"
    " issues(filter: $filter, first: $first, orderBy: updatedAt) { nodes {"
    + ISSUE_FIELDS
    + DETAIL_FIELDS
    + " } } }"
)
SEARCH_QUERY = (
    "query($term: String!, $filter: IssueFilter, $first: Int!) {"
    " searchIssues(term: $term, filter: $filter, first: $first) { nodes {"
    + ISSUE_FIELDS
    + DETAIL_FIELDS
    + " } } }"
)


def clamp(limit, default, maximum):
    """limit as an int in 1..maximum; empty means the default."""
    if limit is None or limit == "":
        return default
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"limit must be an integer, got {limit!r}") from None
    return max(1, min(value, maximum))


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def since_value(text):
    """A Linear DateTimeOrDuration: a duration like 7d / 12h / 2w becomes ISO 8601 `-P7D`
    (that long ago); anything else is taken as an ISO datetime and must parse."""
    match = _DURATION.match(text)
    if match:
        return "-P" + _UNITS[match.group(2).lower()].format(n=match.group(1))
    from datetime import datetime

    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise RwError(
            "invalid_input",
            f"updatedSince must be an ISO datetime or a duration like 7d, 12h or 2w, got {text!r}",
        ) from None
    return text


def build_filter(team=None, state=None, assignee=None, updated_since=None):
    flt = {}
    team = _text(team)
    if team:
        flt["team"] = {"id": {"eq": team}} if _UUID.match(team) else {"key": {"eqIgnoreCase": team}}
    state = _text(state)
    if state:
        if state.lower() == "open":
            # open = not completed and not canceled: triage, backlog, unstarted and started
            flt["state"] = {"type": {"nin": ["completed", "canceled"]}}
        elif state.lower() in STATE_TYPES:
            flt["state"] = {"type": {"eq": state.lower()}}
        else:
            flt["state"] = {"name": {"eqIgnoreCase": state}}
    assignee = _text(assignee)
    if assignee:
        flt["assignee"] = (
            {"isMe": {"eq": True}} if assignee.lower() == "me" else {"email": {"eqIgnoreCase": assignee}}
        )
    since = _text(updated_since)
    if since:
        flt["updatedAt"] = {"gte": since_value(since)}
    return flt


def row(node):
    """The flat shape an agent reads. descriptionSnippet is the start of the description on one
    line; get-issue reads the whole description and the latest comments."""
    issue = issue_from_node(node)
    state = issue.get("state") or {}
    team = issue.get("team") or {}
    assignee = issue.get("assignee") or {}
    return {
        "id": issue["id"],
        "identifier": issue["identifier"],
        "title": issue["title"],
        "descriptionSnippet": snippet(node.get("description")),
        "state": state.get("name"),
        "stateType": state.get("type"),
        "assignee": assignee.get("name"),
        "assigneeEmail": assignee.get("email"),
        "team": team.get("key"),
        "priority": issue.get("priority"),
        "url": issue.get("url"),
        "createdAt": issue["createdAt"],
        "updatedAt": issue["updatedAt"],
        "completedAt": node.get("completedAt"),
        "canceledAt": node.get("canceledAt"),
    }


def list_issues(ctx, team=None, state=None, assignee=None, updated_since=None, limit=None):
    """Newest-updated first."""
    first = clamp(limit, LIST_DEFAULT, LIST_MAX)
    variables = {"filter": build_filter(team, state, assignee, updated_since), "first": first}
    nodes = ((query(ctx, LIST_QUERY, variables).get("issues") or {}).get("nodes")) or []
    return sorted((row(n) for n in nodes), key=lambda r: r["updatedAt"], reverse=True)[:first]


def search_issues(ctx, query_text, team=None, limit=None):
    """Linear's full-text search (searchIssues); best match first."""
    term = _text(query_text)
    if not term:
        raise RwError("invalid_input", "query must be non-empty text")
    first = clamp(limit, SEARCH_DEFAULT, SEARCH_MAX)
    variables = {"term": term, "filter": build_filter(team=team), "first": first}
    nodes = ((query(ctx, SEARCH_QUERY, variables).get("searchIssues") or {}).get("nodes")) or []
    return [row(n) for n in nodes][:first]
