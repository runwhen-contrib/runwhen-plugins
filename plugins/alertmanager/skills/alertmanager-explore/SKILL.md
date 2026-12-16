---
name: alertmanager-explore
description: >-
  GET any allow-listed Alertmanager API v2 read path (status, receivers, alerts, alerts/groups, silences,
  silence/<id>) with any query parameters and read the raw answer. Use when no other Alertmanager skill fits
  the question, to see an alert or silence exactly as Alertmanager returns it, or to explore before a
  specific skill exists. Read-only; never posts alerts or touches silences.
runwhen:
  appliesTo:
    types: [alertmanager]
  tags: [alertmanager, explore, api, alerts]
---

## When to use

- A parameter the other skills don't expose, or the raw shape of an answer.
- `filter` takes matchers, one per value (`{"filter": ["alertname=\"GPUXidError\"", "severity=~\"critical|warning\""]}`),
  ANDed. `receiver` is a regex on receiver names. `active`, `silenced`, `inhibited`, `unprocessed` are
  booleans (all true by default).

## What it tells you

- `body` is Alertmanager's answer unchanged, except that long lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut.
- Errors come back as task errors with Alertmanager's message: `invalid_input` for a bad matcher,
  `not_found` for an unknown silence id, `permission_denied` when the web config or proxy refuses.

## Paths and the API family each needs

| Path | Family |
|---|---|
| status | status |
| receivers | receivers |
| alerts, alerts/groups | alerts |
| silences, silence/{id} | silences |

## What to try next

- Prefer `alertmanager:alertmanager-alerts`, `alertmanager-silences` and `alertmanager-status`: their
  outputs are compact, bounded and typed.
