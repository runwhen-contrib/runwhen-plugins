---
name: zabbix-hosts
description: >-
  Find and read the hosts Zabbix monitors: find-hosts by name, host group, tag or status; get-host
  for one host's interfaces and whether Zabbix can reach them, maintenance, host groups, templates,
  and the problems open on it now. Use for "is ukapp01 monitored", "which hosts are in group X",
  "can Zabbix reach this host", or to turn a host name into a hostid for other tasks.
runwhen:
  appliesTo:
    types: [zabbix]
  tags: [zabbix, host, inventory]
---

## When to use

- `find-hosts` lists hosts: by part of a name (`name: sql`, `name: uk*01`), by host group (`hostGroup:
  Windows servers`), by tag (`tag: env:prod`), or `status: unmonitored` for hosts someone disabled.
- `get-host` is the one-host view: give it the technical name (`ukapp01`), the visible name or the hostid.

## What each task tells you

- `host` is the technical name Zabbix and its agents use; `name` is the visible name people see in the
  frontend. Other tasks take the technical name.
- `status: unmonitored` means monitoring is disabled for the host: no new data, no new problems.
- `availability` sums the interfaces: `unavailable` when Zabbix cannot reach a main interface (agent
  down, firewall, wrong IP), with the reason in that interface's `error`. Hosts monitored only by active
  agent checks often show `unknown`.
- `inMaintenance: true` means a maintenance period is active: problems may be suppressed and actions
  (notifications) paused.
- get-host's `openProblems` are the problems open on the host now, newest first, with severity and how
  long each has been open.

## What to try next

- `zabbix:zabbix-problems/get-problem` with an eventid from `openProblems`.
- `zabbix:zabbix-items/find-items` with `host` to see what the host collects and the last values.
- `zabbix:zabbix-explore/api-call` with `maintenance.get` (`hostids`) for the maintenance window.
