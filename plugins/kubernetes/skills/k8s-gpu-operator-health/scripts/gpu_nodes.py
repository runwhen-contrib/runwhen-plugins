# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_gpu_operator_health.common import cap
from k8s_gpu_operator_health.fetch import gpu_target, load_active_pods, load_nodes
from k8s_gpu_operator_health.gpu import gpu_node_view, is_gpu_node, pending_gpu_pods


def main(ctx, all_nodes=False):
    node = gpu_target(ctx, all_nodes)
    settings = ctx.settings
    resource = settings.gpu_resource
    nodes = load_nodes(ctx, node)
    if not node:
        nodes = [n for n in nodes if is_gpu_node(n, resource)]
    pods = load_active_pods(ctx)
    views = [gpu_node_view(n, pods, resource) for n in nodes]
    views.sort(key=lambda v: (not v["allocatableBelowCapacity"], v["ready"] is not False, v["name"]))
    pending = pending_gpu_pods(pods, resource)
    return {
        "nodes": cap(views, settings.max_items),
        "pendingGpuPods": cap(pending, settings.max_items),
        "counts": {
            "nodes": len(views),
            "gpuCapacity": sum(v["gpuCapacity"] or 0 for v in views),
            "gpuAllocatable": sum(v["gpuAllocatable"] or 0 for v in views),
            "gpusRequested": sum(v["gpusRequested"] for v in views),
            "nodesBelowCapacity": sum(1 for v in views if v["allocatableBelowCapacity"]),
            "pendingGpuPods": len(pending),
            "pendingGpusRequested": sum(p["gpus"] for p in pending),
        },
    }
