---
name: prometheus-query
description: >-
  Run PromQL against Prometheus: instant-query for a value now (or at a moment), range-query for how a
  value moved over time with a first/last/min/max/avg summary per series, and list-metrics to find metric
  names (with type and help) before querying. Use for any metric question: GPU, CPU, memory, latency,
  error rate, saturation, queue depth, network drops, a before/after comparison around a change or alert.
runwhen:
  appliesTo:
    types: [prometheus]
  tags: [prometheus, promql, metrics, timeseries, query]
---

## When to use

- `list-metrics` first when you do not know the metric name: `search` is a regex or substring
  (`DCGM_FI_DEV`, `infiniband`, `time_to_first_token`), `match` narrows to a selector
  (`{job="nvidia-dcgm-exporter"}`). Each name comes with its type (counter, gauge, histogram) and help.
- `instant-query` for the state now, or at `time` (`now-30m`, an RFC 3339 timestamp from an alert).
- `range-query` to see a change: `start` 6h and `end` empty for the last six hours, or an alert's
  `activeAt` minus 30m to plus 30m. The step is chosen to fit `maxPoints` (120 by default).

## How to write the query

- Counters (`_total`, `_count`, `_bucket`): wrap in `rate(x[5m])` or `increase(x[1h])`; never read the
  raw running total.
- Histograms: `histogram_quantile(0.95, sum by (le) (rate(x_bucket[5m])))`; keep `le` in the `by`.
- Aggregate to what you need to compare: `sum by (job)`, `max by (Hostname, gpu)`, `topk(5, ...)`.
- A comparison filters: `DCGM_FI_DEV_XID_ERROR > 0` returns only the GPUs with an XID error; no series
  means none matched, not an error.

## What each task tells you

- `instant-query`: `series` with `labels` and `value` (null with `raw` for NaN or Inf), `resultType`, and
  `total`/`omitted` when more than `maxSeries` series matched. `warnings` carries Prometheus's own
  (partial data from a Thanos querier, a non-histogram in histogram_quantile).
- `range-query`: per series `summary` (`first`, `last`, `min`, `max`, `avg`, `count` of points with a value)
  and `points` as `[UTC seconds, value]`; `step` says the resolution used.
- `list-metrics`: `items` of `name`, `type`, `help`, `unit`.

## How to read the result

- No series is a fact: nothing matched the selector (a wrong label value, a metric this server does not
  have, or a target that stopped reporting). Check `list-metrics` or `prometheus:prometheus-targets` before
  concluding the thing is healthy.
- A gap in `points` (missing timestamps) means no sample: the target was down or the series did not exist.
- `invalid_input` with `bad_data` is a PromQL parse error; the message names the position.

## What to try next

- `prometheus:prometheus-alerts/list-alerts` for what Prometheus's own rules already flag.
- `prometheus:prometheus-targets/list-targets` when a series is missing: is its target down?
- `prometheus:prometheus-ai-factory/health-signals` for the GPU, DPU/TMM, inference and fabric signals in one call.
- `prometheus:prometheus-explore/api-get` on `series` or `label/<name>/values` for label discovery.
