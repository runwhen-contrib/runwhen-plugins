---
name: bigpanda-incidents
description: >-
  Read BigPanda incidents and the alerts correlated into them: list-incidents searches an environment
  (newest change first) by BPQL, folder or time window and shows each incident's status, severity, hosts,
  checks, source systems, incident tags and AI root cause; get-incident reads one incident with all its
  alerts and tags. Use for "what is BigPanda alerting on", "is there an incident on host X", or to explain
  an incident id an event or a ServiceNow ticket names.
runwhen:
  appliesTo:
    types: [bigpanda]
  tags: [bigpanda, incident, alert, aiops]
---

## When to use

- `list-incidents` answers "what is open" and "what changed lately". With no inputs it returns the
  connection environment's 20 most recently changed incidents, active or resolved; `folder: active` keeps
  the open ones, `folder: unhandled` the ones nobody has picked up. `query` takes BPQL over incident and
  alert tags: `host = ukapp01`, `check = "*CPU*"`, `source_system = oim.netcool`, `status IN [critical,
  warning]`, combined with AND / OR.
- `get-incident` explains one incident. Give it the 24-character id from a list, an event payload, or a
  ticket (ServiceNow incidents opened by BigPanda usually carry it).
- Another environment: pass its id as `environment` (`bigpanda:bigpanda-environments/list-environments`).

## What each task tells you

- An incident groups alerts BigPanda correlated (same host, same check, a correlation pattern).
  `status` is the worst current alert status: Critical, Warning, Unknown, or Ok once every alert
  recovered (then `active` is false and `end` is set). `flapping` means it keeps changing state.
- `hosts`, `checks` and `sourceSystems` collect the alerts' tags; `title` is the first alert's primary and
  secondary values (usually host and check), as BigPanda's console shows it.
- Each alert has its `sourceSystem` (the integration that sent it, e.g. a Netcool or Zabbix integration),
  `primaryValue` and `secondaryValue`, `description`, `start`/`lastChange`/`end`, and every tag in `tags`
  (cmdb_ci, business_app, ... as the organization enriches them).
- `aiRootCause` is BigPanda's generated suggestion when the organization has it on. It is often generic;
  confirm it against the monitoring tool that raised the alert.
- Times are UTC. `total` and `omitted` say whether the list was cut by `limit`.

## How to read the result

- One host with several checks in one incident points at the host; one check across many hosts points at
  something they share (a network segment, a dependency, a bad deploy).
- An alert's source tells you where to look next: the monitoring tool behind it (Zabbix, Dynatrace, ...)
  has the metric history BigPanda does not.
- Incidents that resolve and reopen every few minutes (`flapping`) are a threshold sitting on the edge, not
  a new failure each time.

## What to try next

- `bigpanda:bigpanda-explore/api-get` with `incidents/<id>/activities` for who acknowledged, commented on,
  shared or snoozed an incident, or `environments/<id>/incidents/<id>/tags` for every incident tag.
- The monitoring tool that sent the alert, for the host's metrics around `start`.
