# Changelog

## 0.3.0

- New skill `linear-issues` (read-only): `list-issues` (filter by team, state, assignee, updatedSince;
  newest-updated first) and `search-issues` (Linear `searchIssues` full-text), so an agent can find
  issues without an id.

## 0.2.0

- `issue.changed` declares its subject (`issue`) and a payload schema; its poll and refetch tasks
  return `rw.events.v1`.
- New refetch task `get-issue-event`: the webhook path now yields envelopes. `self` comes from the
  later of the issue's newest history entry and newest comment.
- New writes: `add-comment`, `update-comment` and `set-issue-state` (objects `linear/comment`,
  `linear/issue`).
- New read `list-teams`, for template params.
- New agent template `issue-agent`: one status comment per issue, state changes need approval.
