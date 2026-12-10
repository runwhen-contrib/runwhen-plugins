---
name: zabbix-explore
description: >-
  Call any allow-listed Zabbix API read method (host.get, item.get, trigger.get, problem.get,
  event.get, history.get, trend.get, alert.get, maintenance.get, service.get, sla.getsli,
  template.get, httptest.get, auditlog.get, ...) with any parameters, and read the raw JSON-RPC
  result. Use when no other Zabbix skill fits the question, or to explore what the server holds
  before a specific skill exists. Read-only; never reaches users, tokens, media types or macros.
runwhen:
  appliesTo:
    types: [zabbix]
  tags: [zabbix, explore, api]
---

## When to use

- The question needs a method or a parameter the other skills do not expose: maintenance windows
  (`maintenance.get`), who was notified about a problem (`alert.get` with `eventids`), web scenarios
  (`httptest.get`), template contents (`template.get`), business services and SLAs (`service.get`,
  `sla.getsli`), the audit log of who changed what (`auditlog.get`, Super admin only), trigger
  dependencies (`trigger.get` with `selectDependencies`), or a `filter`/`search` the other tasks do not
  build.
- `params` is the method's `params` object exactly as the Zabbix API manual documents it, for example
  `{"output": ["hostid", "name"], "search": {"name": "sql"}, "limit": 20}`.

## What it tells you

- `result` is Zabbix's answer unchanged, except that a long list is cut from the end to stay under
  `maxBytes` (`truncated`, `omitted`) and fields that can hold a secret (passwords, SNMPv3
  passphrases, PSKs, SNMP communities) are masked.
- Every value is a string in Zabbix's answers, ids and numbers included. Times are Unix seconds.
- event.get, problem.get, history.get, trend.get, alert.get and auditlog.get get `limit: 1000` when you
  pass neither `limit` nor `countOutput`; `note` says so.
- Errors come back as task errors with Zabbix's message: `invalid_input` for a bad parameter (the
  message names it, e.g. `Invalid parameter "/output/1": value must be one of ...`), `permission_denied`
  when the role does not allow the method (`No permissions to call "x.y".`).

## Useful patterns

| Question | method and params |
|---|---|
| Is the host in maintenance, until when? | `maintenance.get` `{"hostids": ["10501"], "output": "extend", "selectTimeperiods": "extend"}` |
| Who was notified about a problem? | `alert.get` `{"eventids": ["8812001"], "output": ["clock", "sendto", "subject", "status", "error"]}` |
| Triggers in PROBLEM state on a host | `trigger.get` `{"hostids": ["10501"], "only_true": true, "filter": {"value": 1}, "expandDescription": true}` |
| Count rather than list | add `"countOutput": true` |

## What to try next

- Prefer `zabbix:zabbix-problems`, `zabbix:zabbix-hosts` and `zabbix:zabbix-items` when they fit: their
  outputs are compact, typed, and use names instead of ids.
