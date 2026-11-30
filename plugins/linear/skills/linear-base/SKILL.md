---
name: linear-base
description: >-
  The Linear integration's own skill, read-only. check verifies the API key (the
  viewer query) and is the connection's permission check; get-issue reads one issue
  by id or identifier; poll-issues lists the issues changed since a cursor as
  trigger envelopes. Use to confirm a Linear connection works, to look at an
  issue, or as the schedule delivery of the issue.changed trigger.
runwhen:
  role: [permission-check]
  appliesTo:
    types: [linear/workspace]
  tags: [linear, issue, permission-check, trigger]
---

## When to use

Reach for `check` when a Linear connection is new or an issue read fails with
`permission_denied`: it reports who the key belongs to and whether the key can read. The platform
runs it itself when a connection is confirmed. `get-issue` returns one issue (state, team,
assignee, labels, priority, timestamps). `poll-issues` is what the `issue.changed` trigger runs
every 2 minutes when the webhook is not (or not yet) delivering.

All three tasks only read: GraphQL queries to `https://api.linear.app/graphql` with the
connection's API key, which reaches curl through the environment and never appears in a command line.

## What each task tells you

- `check` returns `access` (`read` granted once the viewer query answers; `write` is
  `unverified` because Linear reports no key scopes and the check never mutates) and `viewer`
  (`id`, `name`). The trigger compares the viewer id with who made a change to set `self`. The
  access report's `root.canonicalKey` is the Linear organization id (`organizationId`), which
  papi keys the connection's `linear/workspace` root on.
- `get-issue` returns `issue`. A missing issue is `not_found`.
- `poll-issues` returns `events` (D144 envelopes, oldest first) and `nextCursor`. With no cursor
  it reads nothing and returns the current time, so a new trigger starts from now. `kind` is
  `closed` when the state type is `completed` or `canceled`, `created` when the issue has not
  changed since it was created, else `updated`. `self` is true when the key's own user made the
  last change. `version` is `updatedAt`; a repeated read of the same change has the same version.

## Limits

One run reads at most `maxPages` pages of 100 issues, starting from the oldest change. When more
changed than that, `nextCursor` is the newest change emitted and the next run reads the rest;
issues that share the newest `updatedAt` read are held back to the next run, so nothing is skipped.
