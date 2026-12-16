---
name: alertmanager-alerts
description: >-
  List the alerts Alertmanager holds and the groups it notified them in: alert name, severity, state
  (active, silenced, inhibited), labels, summary, runbook, receivers, since when, and which silence or alert
  suppresses it. Filter by label matchers (alertname, severity, namespace, node, any label) and receiver.
  Use for "what is alerting", "what did on-call get paged for", "why was this alert not notified", or an
  alert a run was started for.
runwhen:
  appliesTo:
    types: [alertmanager]
  tags: [alertmanager, alerts, alerting, oncall]
---

## When to use

- `list-alerts` for what is firing now. `filter` takes label matchers the way Prometheus writes them:
  `alertname="GPUXidError"`, `severity=~"critical|warning"`, `node="osl1-r07-gpu03"`, ANDed. Set
  `silenced` and `inhibited` false to see only what would be notified.
- `list-groups` for how the routing tree grouped them (by its `group_by` labels) and which receiver got
  each group: what one notification contained.

## What each task tells you

- `list-alerts`: `items` with `fingerprint` (the alert's identity: the alert.firing event's subject key),
  `alertname`, `state` (active, suppressed, unprocessed), `severity`, `startsAt`, `labels`, `summary`,
  `description`, `runbookUrl`, `receivers`, `silencedBy` (silence ids), `inhibitedBy` (fingerprints of the
  alerts that inhibit it); plus `byState`, `bySeverity` and `byAlertname` over every match.
- `list-groups`: per group `labels`, `receiver`, `alerts`, `byState`, `alertnames` and its alerts.

## How to read the result

- Alertmanager only holds alerts that are firing: a resolved alert is gone. For history, ask Prometheus
  (`ALERTS` series) or the ticketing system the receiver writes to.
- `suppressed` with `silencedBy`: someone silenced it (see `alertmanager:alertmanager-silences/get-silence`);
  with `inhibitedBy`: a more severe alert with the same `equal` labels is firing (an inhibit rule).
- Several alerts that started within a minute or two of each other usually share a cause; the earliest
  and most specific one (a GPU, a node, a link) is the place to start, the SLO alerts are the symptoms.
- The alert's `labels` name what it is about (node, Hostname and gpu, device and instance, namespace,
  target_namespace): use them to query the source system.

## What to try next

- `prometheus:prometheus-query/range-query` with the alert's expression (its `generatorURL` carries it) to
  see the trend.
- `alertmanager:alertmanager-silences/list-silences` to see what is muted and by whom.
- `alertmanager:alertmanager-status/get-status` for the routes and receivers in the running configuration.
