---
name: alertmanager-status
description: >-
  Read Alertmanager's status: cluster health (ready, settling, disabled) and peers, version, when it started,
  the receivers, and the running configuration (routes, group_by, inhibit rules, receivers; secrets masked)
  with its hash. Use to see who an alert is routed to, why alerts were grouped or inhibited, whether the
  configuration changed, or whether the Alertmanager cluster itself is healthy.
runwhen:
  appliesTo:
    types: [alertmanager]
  tags: [alertmanager, status, config, routing]
---

## When to use

- "Who gets paged for X": read the `route` tree in the `config` artifact (matchers, receiver, continue,
  group_by, group_wait, repeat_interval).
- "Why was this alert not notified": an `inhibit_rules` entry (source and target matchers, `equal` labels),
  or a route to the `null` receiver.
- "Did the configuration change": compare `configSha256` with an earlier run.
- Cluster health: `cluster.status` should be `ready` and `peers` the number of replicas; `settling` right
  after a restart, `disabled` for a single instance.

## What it tells you

- `server`: `cluster` (name, status, peers, peerAddresses), `version`, `uptime` (start time),
  `configSha256`, `configBytes`, `receivers`.
- `config` artifact: alertmanager.yml as Alertmanager prints it; secrets appear as `<secret>`.

## What to try next

- `alertmanager:alertmanager-alerts/list-groups` to see the groups the route tree made.
- `prometheus:prometheus-explore/api-get` on `alertmanagers` to check that Prometheus is sending to this
  Alertmanager.
