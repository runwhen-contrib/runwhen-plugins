---
name: prometheus-ai-factory
description: >-
  One call for the health signals of a GPU inference rack from Prometheus: GPU XID errors and GPUs missing
  from allocatable (DCGM), BNK TMM CPU, idle TMMs, drops and per-tenant 5xx (F5 BIG-IP Next for Kubernetes),
  the F5 endpoint picker's KV prefix hit ratio, Dynamo time to first token and queue, Cilium policy drops
  per node, InfiniBand symbol errors and link flaps. Use first when inference is slow, failing or returning
  503s, or a tenant reports errors, and especially when no alert fired.
runwhen:
  appliesTo:
    types: [prometheus]
  tags: [prometheus, gpu, dcgm, bnk, f5, dynamo, cilium, infiniband, ai-factory]
---

## When to use

- A first look at an AI factory (GPU servers with BlueField DPUs running F5 BNK, Dynamo or NIM inference,
  Cilium, InfiniBand) when something is slow or failing. It runs twelve queries and tells you which
  signals breach their thresholds, so you know where to dig.
- `signals` runs a subset (comma-separated names); `time` evaluates at a past moment (an incident's start).

## The signals

| Signal | Query | Breach |
|---|---|---|
| gpuXidErrors | `max by (Hostname, gpu, UUID, pci_bus_id) (DCGM_FI_DEV_XID_ERROR)` | > 0 (the value is the XID: 79 fell off the bus, 48 double-bit ECC, 94/95 contained/uncontained ECC) |
| gpusNotAllocatable | capacity minus allocatable `nvidia_com_gpu` per node (kube-state-metrics) | > 0 |
| tmmCpu | `max by (target_name) (f5_tmm_cpu_utilization)` | > tmmCpuPercent (85) |
| tmmClientConnections | `sum by (target_name) (f5_tmm_clientside_connections_current)` | below tmmIdleShare (0.1) of the busiest TMM |
| tmmDrops | `sum by (target_name) (rate(f5_tmm_dropped_total[5m]))` | > tmmDropsPerSecond (500) |
| virtualServer5xx | `sum by (target_namespace) (rate(f5_tmm_f5_profile_http_responses_5xx_total[5m]))` | > virtualServer5xxPerSecond (1) |
| eppPrefixHitRatio | hit / all `f5_epp_prefix_index_lookups_total` rate per pool | < eppHitRatioMin (0.5) |
| ttftP95 | `histogram_quantile(0.95, sum by (le) (rate(dynamo_frontend_time_to_first_token_seconds_bucket[5m])))` | > ttftP95Seconds (0.5) |
| queuedRequests | `sum by (namespace) (dynamo_frontend_queued_requests)` | > queuedRequests (50) |
| policyDrops | `sum by (node) (rate(hubble_drop_total{reason="POLICY_DENIED"}[5m]))` | > policyDropsPerSecond (5) |
| ibSymbolErrors | `sum by (instance, device, port) (rate(node_infiniband_symbol_error_total[10m]))` | > ibSymbolErrorsPerSecond (0.1) |
| ibLinkDowned | `sum by (instance, device, port) (increase(node_infiniband_link_downed_total[30m]))` | > 0 |

## What it tells you

- `breaching`: the signals with at least one breaching series.
- Per signal: `series` (labels, value, `breach`; `shareOfMax` for tmmClientConnections), breaching series
  first, `total` and `breaches`. A signal with no series means this server has no such metric (or nothing
  matched): that is data, not health. A signal whose query failed carries `error`.

## How to read the result

- Symptoms and causes sit side by side: ttftP95, queuedRequests and virtualServer5xx are symptoms; look at
  the GPU, TMM, EPP, Cilium and InfiniBand signals for where it starts.
- Two TMMs with near-zero client connections while the others carry the load, and no TMM CPU breach, points
  at routing (BGP) rather than capacity: no alert rule fires for it.
- One TMM's CPU high with drops on the same TMM points at its DPU (OVS hardware offload, DOCA).
- A low eppPrefixHitRatio with a rising ttftP95 and normal GPUs points at the endpoint picker's KV-event feed.
- policyDrops on one node together with 5xx for one tenant points at a network policy that no longer admits
  that tenant's source addresses.
- ibSymbolErrors and ibLinkDowned on one port point at a cable or transceiver.

## What to try next

- `prometheus:prometheus-query/range-query` on a breaching signal's `query` to see when it started.
- `prometheus:prometheus-alerts/list-alerts` for the alerts already firing.
- The kubernetes, linux and UFM skills for the component the signal points at.
