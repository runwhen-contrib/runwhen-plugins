---
name: bigpanda-explore
description: >-
  GET any allow-listed BigPanda REST v2.0 read path (environments, an environment's incidents and one
  incident, incident tags, incident tag definitions, incident activities) with any query parameters, and
  read the raw JSON. Use when no other BigPanda skill fits the question, or to explore what the API holds
  before a specific skill exists. Read-only; never reaches API keys, users, roles or integrations.
runwhen:
  appliesTo:
    types: [bigpanda]
  tags: [bigpanda, explore, api]
---

## When to use

- The question needs a path or parameter the other skills do not expose: an incident's activity feed
  (`incidents/<id>/activities`: assignments, comments, shares, snoozes), all of an incident's tags
  (`environments/<env>/incidents/<id>/tags`), the organization's incident tag definitions
  (`incidents/tags/definitions`), a search parameter such as `page_size` (only without `expand`) or `folder`.
- `{environmentId}` in a path is the connection's environment, e.g. `environments/{environmentId}/incidents`.

## Paths

| Path under /resources/v2.0 | Needs |
|---|---|
| environments, environments/{id} | Manage Environments (View) |
| environments/{id}/incidents, .../incidents/{id} | View incidents on that environment |
| environments/{id}/incidents/{id}/tags, .../tags/{tag} | View incidents on that environment |
| incidents/{id}/activities | View incidents |
| incidents/tags/definitions, .../definitions/{id} | Incident Enrichment (View), per BigPanda's roles |

Search parameters: `query` (BPQL), `folder`, `from`/`to` (epoch seconds), `sort_by` (last_change, start,
status, alerts), `page`, `page_size` (at most 10 with `expand=alerts`), `expand=alerts`.

## What it tells you

- `body` is BigPanda's answer unchanged, except that long lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut.
- Errors come back as task errors with BigPanda's message: `invalid_input` for a bad query or parameter,
  `permission_denied` when the key's roles do not cover the path, `not_found` for an unknown id.

## What to try next

- Prefer `bigpanda:bigpanda-incidents` and `bigpanda:bigpanda-environments` when they fit: their outputs
  are compact and typed.
