# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_slinky_health.common import cap, nested
from k8s_slinky_health.fetch import load_crs, load_pods, load_workloads, namespace_target
from k8s_slinky_health.pods import pod_counts, pod_sort_key, pod_view, workload_view
from k8s_slinky_health.common import matches_selector
from k8s_slinky_health.slurm import cr_view, nodeset_for, role_of


def main(ctx):
    namespace = namespace_target(ctx)
    settings = ctx.settings
    controllers = load_crs(ctx, namespace, "controllers", required=True)
    nodesets = load_crs(ctx, namespace, "nodesets")
    loginsets = load_crs(ctx, namespace, "loginsets")
    accountings = load_crs(ctx, namespace, "accountings")
    restapis = load_crs(ctx, namespace, "restapis")
    workloads = load_workloads(ctx, namespace)
    pods = load_pods(ctx, namespace)
    rows = []
    for w in workloads:
        role = role_of(w)
        if role is None:
            continue
        view = workload_view(w)
        selector = (w.get("spec") or {}).get("selector")
        mine = sorted((pod_view(p) for p in pods if selector and matches_selector(p["metadata"].get("labels"), selector)), key=pod_sort_key)
        view.update(role=role, nodeSet=nodeset_for(w, nodesets or []) if role == "worker" else None,
                    pods=nested(mine), podCounts=pod_counts(mine))
        rows.append(view)
    rows.sort(key=lambda r: ((r["ready"] or 0) >= (r["desired"] or 0), r["role"], r["name"]))
    nodeset_views = [cr_view(n) for n in nodesets or []]
    for n in nodeset_views:
        n["workload"] = next((r["name"] for r in rows if r["nodeSet"] == n["name"]), None)
    return {
        "controllers": [cr_view(c) for c in controllers],
        "nodeSets": None if nodesets is None else cap(nodeset_views, settings.max_items),
        "loginSets": None if loginsets is None else [cr_view(x) for x in loginsets],
        "accountings": None if accountings is None else [cr_view(x) for x in accountings],
        "restApis": None if restapis is None else [cr_view(x) for x in restapis],
        "workloads": cap(rows, settings.max_items),
        "counts": {
            "controllers": len(controllers),
            "nodeSets": len(nodesets or []),
            "workloads": len(rows),
            "workloadsShort": sum(1 for r in rows if (r["ready"] or 0) < (r["desired"] or 0)),
            "workerWorkloadsWithoutNodeSet": sum(1 for r in rows if r["role"] == "worker" and r["nodeSet"] is None),
            "workerPods": sum(r["podCounts"]["pods"] for r in rows if r["role"] == "worker"),
            "workerGpus": sum(p["gpus"] for r in rows if r["role"] == "worker" for p in r["pods"]),
        },
    }
