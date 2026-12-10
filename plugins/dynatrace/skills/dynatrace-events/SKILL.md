---
name: dynatrace-events
description: >-
  Read Dynatrace events: list-events shows what happened in a timeframe (deployments, configuration
  changes, process restarts and crashes, CPU saturation, availability and custom events) filtered by type,
  status or entity; get-event reads one. Use for "what changed before this problem", "was anything deployed
  to X", or to see the events behind a problem.
runwhen:
  appliesTo:
    types: [dynatrace]
  tags: [dynatrace, event, change, deployment]
---

## When to use

- `list-events` with `entitySelector` (an entity ID or type plus name) and a window that starts before the
  problem, to find what changed: `CUSTOM_DEPLOYMENT`, `CUSTOM_CONFIGURATION`, `PROCESS_RESTART`,
  `PROCESS_UNAVAILABLE`, `CPU_SATURATED`, `SERVICE_ERROR_RATE_INCREASED`, ...
- `get-event` when you have an eventId and want all its properties.

## What each task tells you

- `eventType` and `title` say what happened, `startTime`/`endTime` when, `entity` where.
- `properties` hold the details Dynatrace or the sender attached: `dt.event.description`, deployment
  name and version, changed configuration, ...
- `problemIds` are the problems the event was correlated into: an event with none did not raise a
  problem.

## How to read the result

- Events are newest first. Many CLOSED events of one type on one entity in a short window is a flapping
  condition.
- `underMaintenance: true` events happened in a maintenance window and usually raise no problem.

## What to try next

- `dynatrace:dynatrace-problems/get-problem` with a problemId from `problemIds`.
- `dynatrace:dynatrace-entities/get-entity` on the event's entity.
