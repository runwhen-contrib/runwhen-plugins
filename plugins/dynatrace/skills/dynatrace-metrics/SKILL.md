---
name: dynatrace-metrics
description: >-
  Find and query Dynatrace metrics: list-metrics finds metric keys by selector or text (cpu, response time,
  failure rate) with unit and dimensions; query-metrics returns data points and a min/max/avg/last summary
  per series for a metricSelector, optionally only for the entities an entitySelector names. Use to check
  a host's or service's CPU, memory, failure rate, response time or request count over time.
runwhen:
  appliesTo:
    types: [dynatrace]
  tags: [dynatrace, metric, timeseries, cpu, latency, errors]
---

## When to use

- `list-metrics` when you do not know the metric key. Common built-ins: `builtin:host.cpu.usage`,
  `builtin:host.mem.usage`, `builtin:host.disk.usedPct`, `builtin:service.response.time` (microseconds),
  `builtin:service.errors.total.rate` (percent), `builtin:service.requestCount.total`,
  `builtin:tech.generic.cpu.usage` (per process), `builtin:tech.generic.processCount`.
- `query-metrics` to read values. Narrow it with `entitySelector`, e.g. `entityId("HOST-...")` or
  `type("SERVICE"),entityName("SessionManager")`. Add a transformation to the selector to split or
  aggregate: `builtin:service.response.time:splitBy("dt.entity.service"):avg`.

## What each task tells you

- Each series has `dimensions` (which entity it is, e.g. `dt.entity.host`), `timestamps`, `values` (null
  where there is no data) and `summary` (min, max, avg, last over the window).
- `resolution` is the time per point Dynatrace used.

## How to read the result

- Compare a window before a problem's `startTime` with one after it. A step change in `summary.max` or
  `last` is what Davis reports as a change point.
- Results are cut at 100 series of 1440 points; `seriesOmitted` counts the series left out.

## What to try next

- `dynatrace:dynatrace-problems/get-problem` for the change points Davis already found.
- `dynatrace:dynatrace-explore/api-get` on `metrics/<key>` for one metric's full descriptor.
