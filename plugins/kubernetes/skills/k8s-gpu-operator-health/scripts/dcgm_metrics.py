# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_gpu_operator_health.budget import Budget
from k8s_gpu_operator_health.common import cap
from k8s_gpu_operator_health.errors import RwError
from k8s_gpu_operator_health.fetch import (
    gpu_target,
    load_daemonset,
    load_namespace_pods,
    load_nodes,
    proxy_metrics,
    selector_arg,
)
from k8s_gpu_operator_health.gpu import flag_rows, gpu_rows, missing_indices, parse_exposition
from k8s_gpu_operator_health.pods import pod_ready

REQUEST_SECONDS = 20
BUDGET_SECONDS = 100  # inside the task's 120s timeout


def main(ctx, all_nodes=False):
    budget = Budget(BUDGET_SECONDS)
    node = gpu_target(ctx, all_nodes)
    settings = ctx.settings
    ns = settings.operator_namespace
    ds = load_daemonset(ctx, ns, settings.dcgm_exporter_daemon_set)
    if ds is None:
        raise RwError(
            "not_found",
            f"no DaemonSet {settings.dcgm_exporter_daemon_set} in {ns}: is dcgmExporter enabled in the ClusterPolicy?",
        )
    pods = load_namespace_pods(ctx, ns, node, selector_arg(ds))
    if node and not pods:
        raise RwError("not_found", f"no dcgm-exporter pod runs on node {node!r}")
    labels = {n["metadata"]["name"]: (n["metadata"].get("labels") or {}) for n in load_nodes(ctx, node)}
    gpus, nodes = [], []
    for pod in pods:
        name, where = pod["metadata"]["name"], (pod.get("spec") or {}).get("nodeName")
        count = labels.get(where, {}).get("nvidia.com/gpu.count")
        entry = {"node": where, "pod": name, "queried": False, "expectedGpus": int(count) if count and count.isdigit() else None,
                 "reportedGpus": None, "missingGpus": None, "error": None}
        nodes.append(entry)
        if not pod_ready(pod):
            continue
        try:
            body, err = proxy_metrics(ctx, pod, settings.dcgm_exporter_port, "/metrics", budget.timeout(REQUEST_SECONDS))
        except RwError as exc:
            body, err = None, exc
        if err is not None:
            entry["error"] = {"code": err.code, "message": err.message}
            ctx.error(err.code, err.message, scope=f"pods/{name}")
            continue
        rows = flag_rows(gpu_rows(parse_exposition(body), where), settings.temperature_celsius)
        entry.update(queried=True, reportedGpus=len(rows), missingGpus=missing_indices(entry["expectedGpus"], rows))
        gpus += rows
    if pods and not any(n["queried"] for n in nodes) and any(n["error"] for n in nodes):
        first = next(n["error"] for n in nodes if n["error"])
        raise RwError(first["code"], first["message"])
    gpus.sort(key=lambda r: (not r["xidNonZero"], not r["uncorrectableErrors"], not r["atOrAboveTemperature"], r["node"] or "", r["gpu"] or 0))
    nodes.sort(key=lambda n: (not n["missingGpus"], n["queried"], n["node"] or ""))
    return {
        "gpus": cap(gpus, settings.max_items),
        "nodes": cap(nodes, settings.max_items),
        "counts": {
            "exporters": len(pods),
            "queried": sum(1 for n in nodes if n["queried"]),
            "gpus": len(gpus),
            "missingGpus": sum(len(n["missingGpus"] or []) for n in nodes),
            "xidNonZero": sum(1 for g in gpus if g["xidNonZero"]),
            "uncorrectableErrors": sum(1 for g in gpus if g["uncorrectableErrors"]),
            "atOrAboveTemperature": sum(1 for g in gpus if g["atOrAboveTemperature"]),
        },
    }
