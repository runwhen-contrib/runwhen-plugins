---
name: prometheus-alerts
description: >-
  Read Prometheus's own alerting: list-alerts shows what its rules have firing or pending now (name,
  severity, labels, summary, runbook, since when, value); list-rules shows every rule group and rule with
  health, last evaluation error, state and expression. Use for "what is alerting", why an alert did or did
  not fire, what an alert's expression and threshold are, or whether rule evaluation itself is failing.
runwhen:
  appliesTo:
    types: [prometheus]
  tags: [prometheus, alerts, rules, alerting]
---

## When to use

- `list-alerts` for "what is Prometheus alerting on right now". Filter with `state` (firing or pending)
  and `alertname` (comma-separated).
- `list-rules` for the rules behind the alerts: the expression (`query`), `forSeconds`, labels, and
  whether a rule's evaluation fails (`health` not ok, `lastError`). `onlyProblems` keeps unhealthy,
  firing and pending rules.

## What each task tells you

- `list-alerts`: `items` (alertname, state, severity, labels, summary, description, runbookUrl, activeAt,
  value of the expression), plus `byState` and `byAlertname` over all alerts. `activeAt` is when the alert
  went pending; it fires after the rule's `for`.
- `list-rules`: `groups` (file, interval, lastEvaluation, evaluationSeconds, counts of rules, unhealthy,
  firing, pending) and `rules`, unhealthy first, then firing, pending, inactive.

## How to read the result

- This is Prometheus's view. Alertmanager may still silence, inhibit or group these alerts before anyone is
  notified; use `alertmanager:alertmanager-alerts` for what was routed and to whom.
- A pending alert has met its condition for less than `forSeconds`.
- A rule with `health: err` and a `lastError` never fires, whatever the metrics say: that is a finding.
- A group whose `evaluationSeconds` is close to `intervalSeconds` is evaluating too slowly.
- No alerts is not "healthy": some failures never cross a rule's threshold (traffic moving away from a
  member of a pool, for instance). Check the metrics too.

## What to try next

- `prometheus:prometheus-query/range-query` with the rule's `query` around `activeAt` to see the trend.
- `prometheus:prometheus-ai-factory/health-signals` for the signals no rule covers.
