---
name: zabbix-problems
description: >-
  Read Zabbix problems and trigger events: list-problems finds what is alerting now (by severity,
  host, host group, tag, acknowledgement); get-problem reads one problem by eventid with its trigger,
  the items it evaluates, and who acknowledged or commented on it; list-events shows problems and
  recoveries over a timeframe, resolved ones included. Use for "what is Zabbix alerting on",
  "problems on host X", "did this flap", or to explain a problem an event or ticket names.
runwhen:
  appliesTo:
    types: [zabbix]
  tags: [zabbix, problem, alert, trigger]
---

## When to use

- `list-problems` answers "what is broken now". With no inputs it returns every open problem the
  identity can see, newest first. `minSeverity: High` keeps High and Disaster; `host: ukapp01` uses the
  technical host name; `recent: true` adds problems resolved in the last few minutes.
- `get-problem` explains one problem. Give it the `eventid` from list-problems, list-events or a
  `problem.changed` event (a ticket from Zabbix usually quotes the event id too).
- `list-events` covers history: what fired and recovered on a host over the last day or week. Resolved
  problems leave list-problems after a few minutes but stay here until housekeeping removes them.

## What each task tells you

- A problem's `name` is the trigger name with its macros resolved when the problem was raised, so a
  number in it (`... high amount of CPU (99.55 %)`) is the value at that moment, not now.
- `severity` runs 0-5: Not classified, Information, Warning, Average, High, Disaster.
- `durationSeconds` is how long it has been open (or was open, once resolved). `acknowledged` means a
  person acknowledged it in Zabbix; `suppressed` means a maintenance period hides it.
- `hosts` come from the trigger; a trigger can span hosts, most don't. `hostGroups` are those hosts'
  groups, the usual way teams own hosts.
- get-problem's `trigger.expression` says what fired (`min(/ukapp01/system.cpu.util,5m)>95`: CPU above 95%
  for 5 minutes); `items` are the item(s) it reads, with their last values; `acknowledges` lists every
  action people took, oldest first.
- list-events: a `problem` event with `recoveryEventid: null` is still open; `recovery` events carry the
  trigger id, not the problem's id, so match them to problems by `triggerid` and time.

## How to read the result

- Several problems with the same name on one host, each open a few minutes, are a flapping trigger: look
  at the item's history (`zabbix:zabbix-items/get-history`) rather than at one problem.
- A problem on an agent's availability item (`agent.ping`, "Zabbix agent is not available") means Zabbix
  lost the host, not that the host is down: check the host's other monitoring before concluding.
- `more: true` means `limit` cut the list.

## What to try next

- `zabbix:zabbix-items/get-history` with the itemid from get-problem's `items` to see the value before
  and after the problem was raised.
- `zabbix:zabbix-hosts/get-host` for the host's interfaces, availability, maintenance and other open
  problems.
- `zabbix:zabbix-explore/api-call` with `alert.get` (`eventids`) to see who was notified, or
  `maintenance.get` to see whether a maintenance window covers the host.
