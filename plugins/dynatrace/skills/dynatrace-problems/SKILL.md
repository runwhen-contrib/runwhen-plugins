---
name: dynatrace-problems
description: >-
  Read Dynatrace (Davis) problems: list-problems finds open or recent problems by severity, impact,
  management zone, affected entity or text; get-problem reads one problem (problemId or P-12345) with the
  evidence Davis correlated, its root cause, impact and comments. Use for "what is Dynatrace alerting on",
  "is there a problem on service X", or to explain a problem an event or ticket names.
runwhen:
  appliesTo:
    types: [dynatrace]
  tags: [dynatrace, problem, alert, root-cause]
---

## When to use

- `list-problems` answers "what is broken" and "what was broken in the last N hours". With no inputs it
  returns every problem active in the last 24 hours, newest first. `status: open` keeps only open ones.
- `get-problem` explains one problem. Give it the `problemId` from a list, an event payload, or the display
  ID a person quotes (`P-90000404`).

## What each task tells you

- A problem has `severityLevel` (AVAILABILITY, ERROR, PERFORMANCE, RESOURCE_CONTENTION, ...), `impactLevel`
  (APPLICATION, SERVICES, INFRASTRUCTURE), `startTime`, and `endTime` (null while open).
- `rootCauseEntity` is the entity Davis blames, when it found one. `affectedEntities` are where the
  symptom is; `impactedEntities` are what suffers from it (often services and applications downstream).
- `evidence` (get-problem) lists the events and metric change points behind the problem. Items with
  `rootCauseRelevant: true` are the ones Davis weighed for the root cause. `valueBeforeChangePoint` and
  `valueAfterChangePoint` give the size of a metric change; `description` is Dynatrace's own sentence.

## How to read the result

- Problems that open and close every few minutes on the same entity (same title, new display ID each
  time) are a flapping condition, such as a crash-looping process: look at the pattern, not one problem.
- A problem whose root cause is a process group instance or host while the affected entity is a service
  points at infrastructure under the service, not the service's code.
- `total` and `omitted` say whether the list was cut by `limit`.

## What to try next

- `dynatrace:dynatrace-entities/get-entity` on the root cause to see what runs on it and what calls it.
- `dynatrace:dynatrace-events/list-events` with `entitySelector: entityId("<root cause id>")` for
  deployments, restarts and config changes just before `startTime`.
- `dynatrace:dynatrace-metrics/query-metrics` to see the evidence metric around the problem's start.
