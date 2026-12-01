---
name: linear-issues
description: >-
  Find Linear issues without knowing an id. list-issues returns the latest or recently updated
  issues, filtered by team, state (open, started, completed), assignee (me or an email) and how
  recently they changed; search-issues finds issues by text. Use for "fetch the latest tickets",
  "recent or open issues", "what is assigned to me", or "find the issue about X".
runwhen:
  appliesTo:
    types: [linear]
  tags: [linear, issue, list, search, recent, assigned]
---

## When to use

- `list-issues` answers "latest", "recent", "open" and "assigned to me" questions. Results are
  newest-updated first, so with no filters it is the latest activity.
- `search-issues` answers "find the issue about X": a text query, best match first.
- `get-issue` (in linear-base) reads one issue in full when you already have its id or
  identifier (ENG-123). Take the identifier from a list or search result.

## Filters (list-issues)

- `team`: team key (ENG) or id. `list-teams` in linear-base lists the keys.
- `state`: `open` (not completed and not canceled: triage, backlog, unstarted and started), a state
  name (`In Progress`) or a type: `triage`, `backlog`, `unstarted`, `started`, `completed`,
  `canceled`.
- `assignee`: `me` (the connection's user) or an email.
- `updatedSince`: an ISO datetime or a duration such as `12h`, `7d`, `2w`.
- `limit`: default 20, at most 100 (search-issues: at most 50).

Each issue has `identifier`, `title`, `state`, `assignee`, `team`, `priority` (0 none, 1 urgent,
4 low), `url` and `updatedAt`. These tasks only read; comments and state changes are tasks of
linear-base.
