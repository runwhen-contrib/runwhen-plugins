"""The AI-factory health signals: one instant query per signal, each series compared with a threshold.

The metric names are the exporters' own: NVIDIA DCGM exporter (DCGM_FI_*), kube-state-metrics, F5
BIG-IP Next for Kubernetes' OTEL metrics (f5_tmm_*) and endpoint picker (f5_epp_*), NVIDIA Dynamo's
frontend (dynamo_frontend_*), Cilium Hubble (hubble_drop_total) and node-exporter's InfiniBand
collector (node_infiniband_*). A signal whose metrics a server does not have returns no series,
which is data (not an error). Thresholds are settings; a breach is a boolean per series, never a
verdict. Each signal's query and comparison are listed in SKILL.md.
"""

import re
from collections.abc import Mapping

from . import client
from .errors import RwError
from .util import api_time, clamp, epoch, iso, moment, number

# name: (title, query, comparison, setting holding the threshold or a fixed number, unit)
#   comparison: ">" or "<" against the threshold; "share<" breaches a series below threshold x the
#   largest value of the signal (an idle member of a group that should share the load).
SIGNALS = {
    "gpuXidErrors": (
        "Last XID error code per GPU (DCGM); 79 is a GPU that fell off the bus",
        "max by (Hostname, gpu, UUID, pci_bus_id) (DCGM_FI_DEV_XID_ERROR)",
        ">", 0, "xid",
    ),
    "gpusNotAllocatable": (
        "GPUs a node has but does not advertise as allocatable (the device plugin marked them unhealthy)",
        'sum by (node) (kube_node_status_capacity{resource="nvidia_com_gpu"}) - '
        'sum by (node) (kube_node_status_allocatable{resource="nvidia_com_gpu"})',
        ">", 0, "gpus",
    ),
    "tmmCpu": (
        "BNK TMM CPU utilization per TMM",
        "max by (target_name) (f5_tmm_cpu_utilization)",
        ">", "tmmCpuPercent", "percent",
    ),
    "tmmClientConnections": (
        "BNK TMM client-side connections per TMM; a TMM far below the busiest one is not getting traffic",
        "sum by (target_name) (f5_tmm_clientside_connections_current)",
        "share<", "tmmIdleShare", "connections",
    ),
    "tmmDrops": (
        "BNK TMM dropped packets per second per TMM",
        "sum by (target_name) (rate(f5_tmm_dropped_total[5m]))",
        ">", "tmmDropsPerSecond", "packets/s",
    ),
    "virtualServer5xx": (
        "HTTP 5xx answers per second per tenant namespace at the BNK virtual servers",
        "sum by (target_namespace) (rate(f5_tmm_f5_profile_http_responses_5xx_total[5m]))",
        ">", "virtualServer5xxPerSecond", "responses/s",
    ),
    "eppPrefixHitRatio": (
        "F5 endpoint picker prefix-index hit ratio per InferencePool",
        'sum by (namespace, pool) (rate(f5_epp_prefix_index_lookups_total{result="hit"}[5m])) / '
        "sum by (namespace, pool) (rate(f5_epp_prefix_index_lookups_total[5m]))",
        "<", "eppHitRatioMin", "ratio",
    ),
    "ttftP95": (
        "p95 time to first token at the Dynamo frontends",
        "histogram_quantile(0.95, sum by (le) (rate(dynamo_frontend_time_to_first_token_seconds_bucket[5m])))",
        ">", "ttftP95Seconds", "seconds",
    ),
    "queuedRequests": (
        "Requests queued at the Dynamo frontends",
        "sum by (namespace) (dynamo_frontend_queued_requests)",
        ">", "queuedRequests", "requests",
    ),
    "policyDrops": (
        "Packets per second Cilium dropped by policy, per node (Hubble)",
        'sum by (node) (rate(hubble_drop_total{reason="POLICY_DENIED"}[5m]))',
        ">", "policyDropsPerSecond", "packets/s",
    ),
    "ibSymbolErrors": (
        "InfiniBand symbol errors per second per HCA port (node-exporter)",
        "sum by (instance, device, port) (rate(node_infiniband_symbol_error_total[10m]))",
        ">", "ibSymbolErrorsPerSecond", "errors/s",
    ),
    "ibLinkDowned": (
        "InfiniBand link-down events per HCA port in the last 30 minutes (node-exporter)",
        "sum by (instance, device, port) (increase(node_infiniband_link_downed_total[30m]))",
        ">", 0, "events",
    ),
}
DEFAULTS = {
    "tmmCpuPercent": 85.0,
    "tmmIdleShare": 0.1,
    "tmmDropsPerSecond": 500.0,
    "virtualServer5xxPerSecond": 1.0,
    "eppHitRatioMin": 0.5,
    "ttftP95Seconds": 0.5,
    "queuedRequests": 50.0,
    "policyDropsPerSecond": 5.0,
    "ibSymbolErrorsPerSecond": 0.1,
}


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")  # the SDK's own rule


def _snake(key):
    return _CAMEL_BOUNDARY.sub("_", key).lower()


def thresholds(settings):
    """{setting: float} from the task's settings (ctx.settings has snake_case keys; camelCase is
    accepted too), defaults where unset."""
    out = dict(DEFAULTS)
    settings = settings if isinstance(settings, Mapping) else {}
    for key in DEFAULTS:
        value = settings.get(_snake(key), settings.get(key))
        if value is not None:
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                raise RwError("invalid_input", f"setting {key} must be a number, got {value!r}") from None
    return out


def selected(names):
    names = [n.strip() for n in str(names or "").split(",") if n.strip()]
    unknown = [n for n in names if n not in SIGNALS]
    if unknown:
        raise RwError("invalid_input", f"unknown signals {unknown}; known: {', '.join(SIGNALS)}")
    return names or list(SIGNALS)


def judge(op, threshold, series):
    """Each series' `breach`, from the comparison and the threshold."""
    values = [s["value"] for s in series if s["value"] is not None]
    top = max(values) if values else None
    for s in series:
        v = s["value"]
        if v is None:
            s["breach"] = False
        elif op == ">":
            s["breach"] = v > threshold
        elif op == "<":
            s["breach"] = v < threshold
        else:  # share<
            s["breach"] = bool(top) and v < threshold * top
            s["shareOfMax"] = (v / top) if top else None
    return series


def run_signals(ctx, names, at, settings, max_series):
    """{time, breaching, signals: [{name, title, query, comparison, threshold, unit, total, breaches,
    series: [{labels, value, breach}], error?}]}. A signal whose query fails records the error and
    the others still run."""
    max_series = clamp(max_series, 1, 1000, "maxSeries")
    limits = thresholds(settings)
    t = moment(at, epoch(ctx.now()), "time")
    out, failed = [], 0
    for name in selected(names):
        title, query, op, limit, unit = SIGNALS[name]
        threshold = float(limits[limit] if isinstance(limit, str) else limit)
        row = {"name": name, "title": title, "query": query, "comparison": op, "threshold": threshold,
               "unit": unit, "total": 0, "breaches": 0, "series": []}
        try:
            data, _ = client.get(ctx, "query", [("query", query), ("time", api_time(t))])
        except RwError as exc:
            if exc.code in ("permission_denied",) and not out:
                raise
            failed += 1
            row["error"] = f"{exc.code}: {exc}"
            ctx.error(exc.code, f"signal {name}: {exc}", scope=name)
            out.append(row)
            continue
        series = []
        for item in (data or {}).get("result") or []:
            if isinstance(item, dict):
                series.append({"labels": dict(item.get("metric") or {}),
                               "value": number((item.get("value") or [None, None])[1])})
        judge(op, threshold, series)
        series.sort(key=lambda s: (not s["breach"], sorted(s["labels"].items())))
        row.update(total=len(series), breaches=sum(1 for s in series if s["breach"]), series=series[:max_series])
        out.append(row)
    if out and failed == len(out):
        raise RwError("unreachable", f"every signal's query failed; the first: {out[0].get('error')}")
    return {"time": iso(t), "breaching": [r["name"] for r in out if r["breaches"]], "signals": out}
