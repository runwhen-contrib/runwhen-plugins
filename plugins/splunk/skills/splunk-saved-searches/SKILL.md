---
name: splunk-saved-searches
description: >-
  List Splunk's saved searches, reports and alerts (name, app, schedule, trigger condition, severity, actions, the
  indexes their SPL reads) and read one in full with how the scheduler ran it: each run's status, result count, run
  time, whether it alerted or was throttled or skipped. Use for "which alerts watch this index", "what does this
  alert check", "did it run", or "why didn't it fire".
runwhen:
  appliesTo:
    types: [splunk]
  tags: [splunk, alert, saved-search, report]
---

## When to use

- Which alerts cover something: `list-saved-searches` with `index` (e.g. `hsm_prod`), `nameContains`, `app`, or
  `alertsOnly`.
- What an alert checks and when it runs: `get-saved-search` returns its SPL, dispatch window (`earliest`/`latest`),
  cron schedule, trigger condition, severity and actions.
- Whether it ran and what happened: the same task's `runs`, from the scheduler's own log (index=_internal
  sourcetype=scheduler) over `since` (default the last 24 hours).

## How to read the result

- `alert` is null for a report or a plain saved search. `alert.type` with `comparator` and `threshold` is the
  trigger (number of events greater than 0, ...); `suppress` and `suppressPeriod` are throttling.
- `indexes` are the indexes the SPL names with `index=`; a macro or eventtype can hide others.
- Runs: `status` success, skipped (the scheduler couldn't start it: `reason` says why, often concurrency limits),
  continued or deferred. `resultCount` above the threshold with `alertActions` set means it alerted;
  `suppressed: true` means it matched but was throttled. No runs at all: the search is disabled, unscheduled, the
  window is too short for its cron schedule, or the role can't read `_internal`.

## What to try next

- `splunk:splunk-alerts/list-fired-alerts` with `savedSearch` for its triggered instances.
- `splunk:splunk-search/search` with the alert's `search` and a wider window to see what it would have seen.
