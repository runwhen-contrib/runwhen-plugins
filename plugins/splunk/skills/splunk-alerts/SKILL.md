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

- "What is Splunk alerting on right now?": `list-fired-alerts` with no input lists every triggered instance Splunk
  still keeps, newest first, plus a count per alert in `bySavedSearch`.
- One alert's history: `list-fired-alerts` with `savedSearch` (the exact name, spaces and brackets included).
- What triggered it: `get-alert-results` with an instance's `sid` returns the rows of that search run.

## How to read the result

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
