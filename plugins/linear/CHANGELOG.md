# Changelog

## 0.5.0

- Adds an issue conversation: agents reply on the issue that started the run, and outputs can open a conversation on an existing issue with a summary and Continue link.
- Uses the existing `issue.changed` event for new comment replies, carrying each comment's text and id. Own comments are marked as self changes; edited comments do not start another turn. One Issues and Comments webhook registration serves both issue changes and replies.
- The API key needs **Write access to reply**. Read access still supports observation. Existing comment and state skills remain available.
- The issue-agent template reports through `say`; the platform posts its conversation replies. **Upgrade caution:** existing 0.4.2 agents retain their saved instructions to call `add-comment` or `update-comment`. After installing 0.5.0, the platform can also post their final answer automatically, producing a second comment. Republish those agents with the new `say` template before using conversation replies.
- Unedited comments are recognized through Linear's `editedAt`, even when their creation and update times differ. Poll cursors follow the timestamps each stream reads, remain unchanged on empty polls, and advance over suppressed items without using the runner clock.
- Retry checks tolerate Linear's Markdown formatting while still checking comment identity and ownership. Long replies are shortened to fit, preserving the Continue link.

## 0.4.2

- Use connector/connection terminology in plugin content. No permission changes.

## 0.4.1

- Remove retired agent-template write declarations so the plugin validates with the current SDK.
- Task permissions and approval-policy behavior are unchanged.

## 0.4.0

- Adds optional connector `eventIdentity` input with the Linear organization UUID as `authority`; `check` returns `viewer.organizationId` for setup. Read-only task connections may omit it. **Upgrade prerequisite:** before enabling event subscriptions, configure the authority and admin-confirmed actor links. Existing event connections without this identity configuration fail closed for human actors after upgrade. No automatic user linking or email matching.

- Bind webhook refetches to authenticated Linear occurrence IDs, actors and source revisions; explicit issue removals emit `deleted` instead of treating a missing issue as deletion. Requires the platform `linear.issue` edge profile.
- Webhook comment refetches address the signed comment ID directly and verify its issue and revision; latest-activity reads explicitly order comments by `updatedAt`, so editing an older comment is observed.
- Poll and webhook envelopes report actor organization identity and share comment-aware self detection and revision selection. Polling reads issues selected by their `updatedAt`; comment-only changes that leave it unchanged, and hard deletes, require Issues + Comments webhooks.
- Completed and canceled state types continue to emit `closed`; write tasks continue to report ledger objects.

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
