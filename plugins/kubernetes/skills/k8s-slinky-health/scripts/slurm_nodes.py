# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_slinky_health.common import cap
from k8s_slinky_health.fetch import controller_pod, load_pods, namespace_target, pod_index, scontrol
from k8s_slinky_health.slurm import node_view, parse_records, partition_view


def main(ctx):
    namespace = namespace_target(ctx)
    pods = load_pods(ctx, namespace)
    pod = controller_pod(pods)
    index = pod_index(pods)
    nodes = [node_view(r, index) for r in parse_records(scontrol(ctx, namespace, pod, "show", "node"))]
    partitions = [partition_view(r) for r in parse_records(scontrol(ctx, namespace, pod, "show", "partition"))]
    nodes.sort(key=lambda n: (n["baseState"] not in ("DOWN", "DRAIN", "FAIL") and not n["notResponding"], n["name"] or ""))
    states = {}
    for n in nodes:
        states[n["baseState"]] = states.get(n["baseState"], 0) + 1
    return {
        "nodes": cap(nodes, ctx.settings.max_items),
        "partitions": cap(partitions, ctx.settings.max_items),
        "counts": {
            "nodes": len(nodes),
            "byState": [{"state": k, "count": v} for k, v in sorted(states.items(), key=lambda kv: str(kv[0]))],
            "notResponding": sum(1 for n in nodes if n["notResponding"]),
            "gpus": sum(n["gpus"] or 0 for n in nodes),
            "gpusAllocated": sum(n["gpusAllocated"] or 0 for n in nodes),
            "withoutPod": sum(1 for n in nodes if n["pod"] is None),
        },
        "controllerPod": pod["metadata"]["name"],
    }
