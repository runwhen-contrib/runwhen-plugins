# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_gpu_operator_health.common import cap
from k8s_gpu_operator_health.fetch import (
    gpu_target,
    load_cluster_policies,
    load_daemonsets,
    load_deployment,
    load_drivers,
    load_namespace_pods,
)
from k8s_gpu_operator_health.gpu import cluster_policy_view, component_of, driver_view, operand_sort_key
from k8s_gpu_operator_health.pods import pod_counts, pod_sort_key, pod_view, workload_view


def main(ctx, all_nodes=False):
    node = gpu_target(ctx, all_nodes)
    settings = ctx.settings
    policies = load_cluster_policies(ctx)
    policy = sorted(policies, key=lambda p: p["metadata"]["name"])[0] if policies else None
    view = cluster_policy_view(policy)
    namespace = (view or {}).get("namespace") or settings.operator_namespace
    drivers, state = load_drivers(ctx)
    operands = []
    for ds in load_daemonsets(ctx, namespace):
        row = workload_view(ds)
        row["component"] = component_of(ds["metadata"]["name"])
        operands.append(row)
    operands.sort(key=operand_sort_key)
    pods = None
    if node:
        pods = sorted((pod_view(p) for p in load_namespace_pods(ctx, namespace, node)), key=pod_sort_key)
    return {
        "clusterPolicy": view,
        "drivers": {
            "applicable": state != "absent",
            "items": None if state == "denied" else [driver_view(d) for d in drivers or []],
        },
        "operator": workload_view(load_deployment(ctx, namespace, settings.operator_deployment)),
        "operands": cap(operands, settings.max_items),
        "pods": None if pods is None else cap(pods, settings.max_items),
        "counts": {
            "clusterPolicies": len(policies),
            "operands": len(operands),
            "operandsNotFullyReady": sum(1 for o in operands if (o["ready"] or 0) < (o["desired"] or 0)),
            "operandsUnavailable": sum(1 for o in operands if o["unavailable"]),
            "namespace": namespace,
            **({"nodePods": pod_counts(pods)} if pods is not None else {}),
        },
    }
