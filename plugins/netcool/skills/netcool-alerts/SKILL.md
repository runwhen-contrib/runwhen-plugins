---
name: netcool-alerts
description: >-
  Read IBM Netcool/OMNIbus alerts (the ObjectServer's alerts.status, what the event list shows):
  list-alerts finds open alerts by severity, node, alert group, manager, location, Summary pattern,
  acknowledgement or how recently they recurred, with counts by severity; get-alert reads one alert by
  Serial, key or Identifier with every column. Use for "what is Netcool alerting on", "alerts on host X",
  "is this alert acknowledged", or to explain an alert an event or ticket names.
runwhen:
  appliesTo:
    types: [netcool]
  tags: [netcool, alert, event-list, omnibus]
---

## When to use

- `list-alerts` answers "what is alerting" and "what is alerting on this host". With no inputs it returns the
  50 most severe open alerts (Severity 1 and up), newest first, plus `total` and `bySeverity` for all that
  matched. Narrow with `node`, `minSeverity` (`major`, `4`), `alertGroup`, `manager`, `location`, `summary`
  (a regular expression), `acknowledged`, `since` (`1h`) or `filter` (any ObjectServer SQL condition).
- `get-alert` explains one alert. Give it the `serial` from a list or an event payload, the `key`
  (`ServerSerial:ServerName`, stable across an ObjectServer pair) or the `identifier`.

## What each task tells you

- `severity` is 0 Clear, 1 Indeterminate, 2 Warning, 3 Minor, 4 Major, 5 Critical. A cleared alert (0) stays in
  the table for a few minutes until the delete_clears automation removes it.
- `node` is the device or host, `manager` the probe or source system that raised it (Zabbix, SNMP traps,
  syslog), `alertGroup` the kind of problem, `alertKey` the instance (an interface, a check item).
- `firstOccurrence` is when the problem started, `lastOccurrence` when the source last repeated it, and `tally`
  how many times the ObjectServer deduplicated it. `stateChange` is the last change of any kind, including an
  operator's acknowledgement.
- `acknowledged` true means an operator took it; `ownerUid` 65534 means nobody owns it.
- `identifier` is the deduplication key: a repeat of the same problem bumps `tally` on the same row instead of
  adding one. `type` 2 (Resolution) rows only clear their problem row.
- `extendedAttributes` (get-alert) holds what the probe put in ExtendedAttr, often the source system's own ids
  (a Zabbix event or trigger id); `url` often links to the source. `columns` has every column by its
  ObjectServer name, custom columns included.

## How to read the result

- Several alerts on one node with different alert groups often share one cause on that node; the same
  alert group on many nodes points at something they share (a network segment, a backend).
- A high `tally` with an old `firstOccurrence` is a long-running or flapping condition, not a new one.
- `omitted` > 0 means `limit` cut the list: read `bySeverity` and narrow instead of raising the limit.
- The ObjectServer often relays alerts from another monitor (`manager`): the source system has the metric
  history; Netcool has the alert's life (who acknowledged it, how often it repeated).

## What to try next

- `netcool:netcool-explore/query-table` on `alerts.journal` with `filter: Serial = <serial>` for the operator
  notes on an alert, or `alerts.details` with `filter: Identifier = '<identifier>'` for the probe's raw tokens.
- `netcool:netcool-explore/query-table` on `alerts.status` with the `filter` this task returned plus a
  `collist` of custom columns your ObjectServer has.
