# Changelog

## 1.3.0

- `linear-base/get-issue` takes the issue as `id` or as `identifier`. Both are optional; one must be given, and `id`
  wins when both are. Agents woken by an `issue.changed` event see `OPS-7` and pass it as `identifier`, Linear's own
  name for it; with only `id` accepted, the first call of every ticket worked in the rw-sut tests failed its input schema.
- No new permissions; existing callers that pass `id` are unchanged.

## 1.2.0

- The `issue-agent` template sets `concurrency: 5` on its `issue.changed` subscription, so up to five issues are
  worked at once instead of one. An issue that arrives while five are being worked is skipped, not queued, and is
  worked only if a later event for it arrives. Needs a papi that accepts `concurrency` in subscriptions.yaml
  (468-platform `v13/finesse`) and runwhen-capability with the matching schema; an older papi refuses the
  template.
- No new tasks, inputs or permissions.

## 1.1.0

- New optional connection input `apiUrl`: the GraphQL endpoint every task calls, by default
  `https://api.linear.app/graphql`, so a connection can reach Linear through a proxy or reach a test system
  that answers for it. It must be https, with no user name, password, query or fragment; a URL with no path
  gets `/graphql`. Tasks read it as `LINEAR_API_URL` (not secret) and keep sending the key only in the
  `Authorization` header. argv holds a curl template (`--variable %LINEAR_API_URL=<default>`,
  `--expand-url`), never the URL, so a fixture replays whatever endpoint it was recorded against; every
  recorded call's argv changed accordingly.
- The `api-key` auth method runs a script (`auth/api_key.py`) instead of the native passthrough, because a
  passthrough cannot hand an input to tasks. The method name, the reference and its key are unchanged: the
  script reads `apiKey`, or the reference's only key whatever it is called, as the passthrough did. Existing
  connections need no change.
- Closed `issue.changed` events (state type completed or canceled, from poll-issues and get-issue-event) carry
  `resolution`: `State: <state name>`, then `Comment: <text>` for the newest comment a person other than the
  connection's own user wrote, cut to 1000 characters. RunWhen's learning runs take a captured closed case's
  reference answer only from the payload keys `resolution`, `comments` and `worklog`, so until now every
  Linear case arrived without one. One more query reads the 10 newest comments of up to 50 closed issues per
  run; later ones, and every one when that read fails, carry the state line alone. poll-issues returns up to
  500 envelopes in one output capped at 256 KiB, so this adds at most about 50 KB to a run, and only closed
  events carry it. The read failing never fails the run: the platform drops a poll whose status is not ok.
- The `issue-agent` template turns chat on for members (`- chat: { access: members }`, `enabled: true`).
  papi admits an event a person caused only when the agent passes its chat check (chat enabled, not paused,
  the person a member), and it sets an agent's chat from this entry: without it, every issue a person
  filed was refused as `actor_chat_denied`. Republish agents made from the 1.0.0 template, or turn chat on
  for them, to have them answer people's issues.
- No new tasks or permissions.

## 1.0.0

- Breaking: declare connector subject fields and explicit conversation v2 targets. Agent templates configure conversations explicitly.

## 0.6.0

- `get-issue` returns the issue's body: `description` (Markdown, cut at a line or word to 16000 characters, with
  `descriptionTruncated`), the latest 5 `comments` oldest first (`id`, `author`, `createdAt`, `body` cut to 4000
  characters with `bodyTruncated`), `moreComments` when there are older ones, and `completedAt` / `canceledAt`.
  Before, an agent saw only the title and state of the issue that woke it.
- `list-issues` and `search-issues` rows add `descriptionSnippet` (the start of the description on one line, at most 300
  characters), `createdAt`, `completedAt` and `canceledAt`, so a search of past changes and incidents shows more than
  titles. Rows still list every key (new ones are null or empty when Linear has nothing).
- The `issue.changed` payload is unchanged and carries no description: poll-issues returns up to 500 envelopes in one
  output, which the SDK caps at 256 KiB. The event and payload schema descriptions now say so, and the `issue-agent`
  template reads the description and recent comments with `get-issue` first and searches Linear's own history.
  Republish agents made from the 0.5.0 template to pick up the new instructions.
- No new tasks, inputs or permissions; every task stays read-only where it was.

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
