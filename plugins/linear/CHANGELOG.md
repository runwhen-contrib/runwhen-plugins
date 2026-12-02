# Changelog

## 0.3.1

- The `issue-agent` template's model is `primary: chat` (was `primary: standard, helpers: [fast]`): `standard` is not a
  platform tier and `fast` can be Azure-only, so agents created from the template fell back to a model the
  gateway refused (502).

## 0.3.0

- Plugin format v2 (D158 D159 D160 D161 D162). **Breaking:** task refs change (`linear-base/check` is
  `connector-linear/check`; `linear-base/poll-issues` and `get-issue-event` are
  `event-linear-issue-changed/...`); the connection is the resource root (`linear/connections/<connection>`), the
  `linear/workspace` root type and `root.canonicalKey` (`organizationId`) are gone. `skills/linear-issues` and
  `linear-base` apply to the connection (`types: [linear]`).
- `events/linear-issue-changed/event.yaml` declares `matchFields` (teamKey, labels, assigneeEmail, priority);
  the poll source pushes `teamKey` down; `get-issue-event` takes `ref` (was `id`). The `issue-agent` template
  subscribes with `event:`.
- New skill `linear-issues` (read-only): `list-issues` (filter by team, state, assignee, updatedSince;
  newest-updated first) and `search-issues` (Linear `searchIssues` full-text), so an agent can find
  issues without an id.
- `list-issues` `state: open` means not completed and not canceled (triage, backlog, unstarted, started); before, `open` matched no state.

## 0.2.0

- `issue.changed` declares its subject (`issue`) and a payload schema; its poll and refetch tasks
  return `rw.events.v1`.
- New refetch task `get-issue-event`: the webhook path now yields envelopes. `self` comes from the
  later of the issue's newest history entry and newest comment.
- New writes: `add-comment`, `update-comment` and `set-issue-state` (objects `linear/comment`,
  `linear/issue`).
- New read `list-teams`, for template params.
- New agent template `issue-agent`: one status comment per issue, state changes need approval.
