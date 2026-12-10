---
name: zabbix-items
description: >-
  Read what Zabbix collects: find-items lists a host's items (CPU, memory, disk, agent ping, ...) with
  their last values; get-history reads an item's raw values over a timeframe with min/avg/max;
  get-trends reads hourly min/avg/max over weeks. Use for "what is ukapp01's CPU now", "CPU over the
  last hour", "has memory been climbing this month", or to see a metric around a problem's start.
runwhen:
  appliesTo:
    types: [zabbix]
  tags: [zabbix, item, metric, history, trend]
---

## When to use

- `find-items` with `host` (and `key` or `name`) answers "what is it now": `lastValue`, `prevValue` and
  `lastClock` come with every item. Common keys: `system.cpu.util` (CPU %), `vm.memory.utilization`
  (memory %), `vfs.fs.size[<fs>,pused]` (disk %), `agent.ping` (1 while the agent answers),
  `net.if.in[...]`/`net.if.out[...]` (traffic), `proc.num[...]` (process count).
- `get-history` for minutes to days: `item: system.cpu.util, host: ukapp01, since: now-2h`. Or pass the
  itemid from find-items or get-problem.
- `get-trends` for days to months: hourly min/avg/max per point.

## What each task tells you

- `valueType`: float and unsigned items are numeric (stats and trends exist); character, log and text
  items return strings.
- `supported: false` means Zabbix cannot collect the item; `error` says why (wrong key, permission on
  the host, agent version).
- `lastClock` far in the past for an enabled item means collection stopped: the agent or the host
  may be unreachable (`zabbix:zabbix-hosts/get-host` shows availability).
- get-history's `stats.first` and `stats.last` show the direction over the window; `truncated: true`
  means `limit` cut the oldest values. `note` warns when the window starts before the item's history
  period.
- get-trends' `num` is how many values the hour had: fewer than the update interval implies means gaps.

## What to try next

- `zabbix:zabbix-problems/list-problems` with the same `host` for problems these values raised.
- `zabbix:zabbix-problems/get-problem` shows the trigger expression an item is tested against.
