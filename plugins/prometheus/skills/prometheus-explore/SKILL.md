---
name: prometheus-explore
description: >-
  GET any allow-listed Prometheus HTTP API v1 read path (query, query_range, series, labels, label values,
  metadata, targets, rules, alerts, alertmanagers, status/config, status/tsdb, status/flags, buildinfo) with
  any query parameters, and read the raw answer. Use when no other Prometheus skill fits the question, to
  see the server's configuration, cardinality (status/tsdb) or flags, or to explore what it holds before a
  specific skill exists. Read-only; never reaches the admin or TSDB APIs.
runwhen:
  appliesTo:
    types: [prometheus]
  tags: [prometheus, explore, api, metrics]
---

## When to use

- The question needs a path or parameter the other skills do not expose: the series a selector matches
  (`series` with `match[]`), a label's values (`label/<name>/values`), the scrape and rule configuration
  (`status/config`), head-block cardinality by metric and label (`status/tsdb`), the server's flags and
  retention (`status/flags`, `status/runtimeinfo`), which Alertmanagers it sends to (`alertmanagers`),
  per-target metric metadata (`targets/metadata`), exemplars (`query_exemplars`).
- Parameters go in `params`; a list repeats the parameter (`{"match[]": ["up", "process_start_time_seconds"]}`).
  Times are UTC seconds or RFC 3339.

## What it tells you

- `data` is Prometheus's `data` unchanged, except that long lists are cut from the end to stay under
  `maxBytes`; `truncated` and `omitted` say what was cut. `warnings` carries Prometheus's own warnings
  and info annotations (a partial answer from a Thanos querier, a histogram_quantile on a non-histogram).
- Errors come back as task errors with Prometheus's message: `invalid_input` for a bad expression or
  parameter (the message names it, e.g. `bad_data: 1:5: parse error`), `permission_denied` when the proxy
  in front refuses the path, `not_found` when the server does not serve it (a Thanos or Mimir querier has
  no `status/config` or `targets`).

## Paths and the API family each needs

| Path | Family |
|---|---|
| query, query_range, query_exemplars, format_query, parse_query | query |
| series, labels, label/{name}/values | series |
| metadata, targets/metadata | metadata |
| rules | rules |
| alerts | alerts |
| targets, scrape_pools, alertmanagers | targets |
| status/{buildinfo,runtimeinfo,flags,config,tsdb,walreplay}, notifications | status |

## What to try next

- Prefer `prometheus:prometheus-query`, `prometheus-alerts` and `prometheus-targets` when they fit: their
  outputs are compact, bounded and typed.
