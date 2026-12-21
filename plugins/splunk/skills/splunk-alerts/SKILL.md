---
name: splunk-alerts
description: >-
  List the alerts Splunk has triggered (fired alerts: which saved search, when, severity, how often) and read the
  rows that triggered one. Use for "what did Splunk alert on", "is this alert firing", "when did it first fire", or
  to see the hosts, codes or counts behind a triggered alert.
runwhen:
  appliesTo:
    types: [splunk]
  tags: [splunk, alert]
---

## When to use

- Investigating one alert: start with `alert-context` and the alert's exact name (`savedSearch`). One call gives the
  saved search's SPL, the newest trigger, an absolute incident window, the rows behind the alert, the warning and
  error signatures that are new or surging around the trigger (by host, with when each began), the errors that were
  already there on those hosts, and the rare change lines around it. Alerts that fired together share one run.
- An incident no alert names ("cards declining since about 14:10"): `alert-context` without `savedSearch` and with
  `triggerTime` (ISO 8601 or epoch seconds). `earliest`/`latest` set an absolute window instead of
  `before`/`after`.
- "What is Splunk alerting on right now?": `list-fired-alerts` with no input lists every triggered instance Splunk
  still keeps, newest first, plus a count per alert in `bySavedSearch`.
- One alert's history: `list-fired-alerts` with `savedSearch` (the exact name, spaces and brackets included).
- What triggered it: `get-alert-results` with an instance's `sid` returns the rows of that search run.

## How to read the result

- `alert-context`: the alert's rows show where the symptom is counted (a gateway's declines, a load balancer's 5xx).
  The component at fault usually logs a signature of its own. Read `signatures.items` for one on a single host
  among several (`hosts`), and for the earliest onset: `lead` marks the three that began earliest, kept however few
  lines they have. `change: new` was absent from the baseline window (four incident windows before it, at most two
  hours); `surge` is at least five times its baseline rate, and `surgeStart` is when it began (its `firstSeen` can be
  a line at the usual rate). A line becomes a signature once hex runs and words with digits are replaced (a JSON
  line by its level, logger and message), so the `sample` keeps the ids, pids and counts the signature hides.
- `steady`: errors on the signatures' hosts at their usual rate. A fault that began before the baseline window (a
  rotated password, a full disk) is here, not in `signatures`. Its `firstSeen` is the first line in the whole span;
  `startedBeforeSpan` means it was already logging when the span began, so it is older than the span.
- `changes`: deploys, restarts, upgrades, switchovers, jobs and configuration changes, each at most once per host,
  oldest first. A change just before the first signature is the first suspect.
- A section with `error` failed or timed out (the task is partial; the other sections stand); `partial: true` means
  Splunk stopped the search at its time limit.
- Follow-up searches: `splunk:splunk-search/search` with `query`, and `window.earliestEpoch` and `window.latestEpoch`
  as earliest/latest, so the same search still covers the incident tomorrow.

- An instance stays listed until the alert's `alert.expires` (24h by default), so the list is "triggered in the last
  day or so", not "currently broken". A steady drip of instances (every 5 minutes) means the condition still holds;
  one old instance means it held once.
- `severity` is alert.severity: 1 debug, 2 info, 3 low, 4 medium, 5 high, 6 critical.
- `digestMode` true: one instance per run with all rows; false: one instance per result row.
- Throttled (suppressed) runs don't add instances; the scheduler history in
  `splunk:splunk-saved-searches/get-saved-search` shows them.
- `get-alert-results` answers `not_found` once Splunk has reaped the job; re-run the alert's SPL with
  `splunk:splunk-search/search` over the window before the trigger time instead.

## What to try next

- `splunk:splunk-saved-searches/get-saved-search` for the alert's SPL, trigger condition and scheduler runs.
- `splunk:splunk-search/search` to widen or slice what the alert's search saw.
