---
name: dynatrace-explore
description: >-
  GET any allow-listed Dynatrace Environment API v2 read path (problems, entities, entityTypes, events,
  eventTypes, metrics, slo, securityProblems, auditlogs, logs/search) with any query parameters, and read
  the raw JSON. Use when no other Dynatrace skill fits the question, or to explore what the API holds
  before a specific skill exists. Read-only; never reaches tokens or settings.
runwhen:
  appliesTo:
    types: [dynatrace]
  tags: [dynatrace, explore, api]
---

## When to use

- The question needs a parameter or a path the other skills do not expose: an SLO's status (`slo`), the
  audit log of who changed what (`auditlogs`), a log search (`logs/search`), entity type metadata
  (`entityTypes/SERVICE`), problem comments in full, a selector the other tasks do not build.
- Reading the next page: pass the previous answer's `nextPageKey` as the only parameter (problems also
  take `fields` beside it).

## What it tells you

- `body` is Dynatrace's answer unchanged, except that long lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut.
- Errors come back as task errors with Dynatrace's message: `invalid_input` for a bad selector or
  parameter (the message names it), `permission_denied` when the token lacks the path's scope (slo.read,
  auditLogs.read, logs.read and securityProblems.read are not in the default setup).

## Paths and the scope each needs

| Path | Scope |
|---|---|
| problems, problems/{id} | problems.read |
| entities, entities/{id}, entityTypes, entityTypes/{type} | entities.read |
| events, events/{id}, eventTypes, eventTypes/{type}, eventProperties | events.read |
| metrics, metrics/{key}, metrics/query | metrics.read |
| slo, slo/{id} | slo.read |
| securityProblems, securityProblems/{id} | securityProblems.read |
| auditlogs, auditlogs/{id} | auditLogs.read |
| logs/search, logs/aggregate | logs.read |

## What to try next

- Prefer `dynatrace:dynatrace-problems`, `dynatrace-entities`, `dynatrace-events` and `dynatrace-metrics`
  when they fit: their outputs are compact and typed.
