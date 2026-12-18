---
name: linear-base
description: >-
  The Linear connector's own skill. get-issue reads one issue by id or identifier, with its
  description and latest comments; list-teams lists team keys; add-comment, update-comment and
  set-issue-state write. Use to read or work an issue, or to keep a status comment current. (The
  permission check lives in connectors/linear, the issue.changed event tasks in
  events/linear-issue-changed.)
runwhen:
  appliesTo:
    types: [linear]
  tags: [linear, issue, comment]
---

## When to use

Reach for `check` when a Linear connection is new or an issue read fails with
`permission_denied`: it reports who the key belongs to and whether the key can read. The platform
runs it itself when a connection is confirmed. `get-issue` returns one issue (state, team,
assignee, labels, priority, timestamps), its description and its latest comments: call it first
when an `issue.changed` event wakes you, because the event's payload has no description.
`poll-issues` is what the `issue.changed` trigger runs every 2 minutes when the webhook is not (or
not yet) delivering.

`get-issue-event` is the webhook's refetch: the same envelope as `poll-issues`, for one issue.
`list-teams` returns the team keys. The writes post to Linear: `add-comment` creates a comment,
`update-comment` rewrites one (so a status comment stays one comment), `set-issue-state` moves an
issue to a named workflow state. Never close an issue without evidence the problem is gone.

Every task talks to the connection's GraphQL endpoint (`https://api.linear.app/graphql` unless its
`apiUrl` input names another) with its API key, which reaches curl through the environment and
never appears in a command line. The key needs Write access for
the three writes.

## What each task tells you

- `check` returns `access` (`read` granted once the viewer query answers; `write` is
  `unverified` because Linear reports no key scopes and the check never mutates) and `viewer`
  (`id`, `name`). The event tasks compare the viewer id with who made a change to set `self`.
- `get-issue` returns `issue`: the event payload's fields (`id`, `identifier`, `title`, `url`,
  `priority`, `state`, `team`, `assignee`, `labels`, `createdAt`, `updatedAt`), plus `completedAt`
  and `canceledAt` (null unless the issue was completed or canceled), `description` (Markdown,
  `""` when there is none, cut to 16000 characters with `descriptionTruncated: true`), and
  `comments`: the latest 5, oldest first, each with `id`, `author` (`id`, `name`, `email`; null for
  an integration), `createdAt` and `body` (cut to 4000 characters with `bodyTruncated: true`).
  `moreComments` is true when there are older comments. A missing issue is `not_found`.
- `poll-issues` returns `events` (D144 envelopes, oldest first) and `nextCursor`. With no cursor
  it reads nothing and returns the current time, so a new trigger starts from now. `kind` is
  `closed` when the state type is `completed` or `canceled`, `created` when the issue has not
  changed since it was created, else `updated`. `self` is true when the key's own user made the
  last change. `version` is `updatedAt`; a repeated read of the same change has the same version.

- `get-issue-event` returns `events` with one envelope. `kind` is `closed` or `updated` (a webhook
  does not say whether the issue is new). `self` is true when the key's own user made the newest
  change: the later of the issue's newest history entry (its actor) and newest comment (its
  author), else the issue's creator. `version` is the issue's `updatedAt`, or the newest comment's
  `updatedAt` when later, so a new comment is a new version.
- `add-comment` and `update-comment` return `objects` with the `linear/comment` (`id`, `url`,
  `title` = first 60 characters of the body, `action` created | updated). Take the id for
  `update-comment` from the object `add-comment` returned.
- `set-issue-state` takes the state's name (case-insensitive, among the issue's team's states) and
  returns the `linear/issue` with `state` and `action` closed (a completed or canceled state) or
  updated. An unknown name fails `invalid_input` and lists the team's states.
- `list-teams` returns `values`, the team keys.

## Limits

One run reads at most `maxPages` (5) pages of 100 issues, starting from the oldest change. When more
changed than that, `nextCursor` is the newest change emitted and the next run reads the rest;
issues that share the newest `updatedAt` read are held back to the next run, so nothing is skipped.
