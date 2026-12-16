# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_dynamo_health.common import cap
from k8s_dynamo_health.dynamo import assign_components, graph_view, nats_view
from k8s_dynamo_health.errors import RwError
from k8s_dynamo_health.fetch import (
    COMPONENT,
    DCDS,
    DGDS,
    GRAPH,
    load_crd,
    load_nats,
    load_pods,
    load_workloads,
    namespace_target,
)
from k8s_dynamo_health.inputs import object_name


def main(ctx, name=""):
    wanted = object_name(name, "name")
    namespace = namespace_target(ctx)
    settings = ctx.settings
    graphs = load_crd(ctx, GRAPH, DGDS, namespace, "DynamoGraphDeployment (nvidia.com)")
    if wanted:
        graphs = [g for g in graphs if g["metadata"].get("name") == wanted]
        if not graphs:
            raise RwError("not_found", f"no DynamoGraphDeployment {wanted!r} in namespace {namespace}")
    dcds = load_crd(ctx, COMPONENT, DCDS, namespace, "DynamoComponentDeployment (nvidia.com)") if graphs else []
    workloads = load_workloads(ctx, namespace) if graphs else []
    pods = load_pods(ctx, namespace) if graphs else []
    mine = assign_components(graphs, dcds)
    gpu = settings.gpu_resource
    views = [graph_view(g, mine[g["metadata"]["name"]], workloads, pods, gpu) for g in graphs]
    views.sort(key=lambda v: (v["ready"] is not False, v["name"] or ""))
    nats = None
    found = load_nats(ctx, settings.nats_stateful_set)
    if found is not None:
        nats = nats_view(*found, gpu)
    return {
        "graphs": cap(views, settings.max_items),
        "nats": nats,
        "counts": {
            "graphs": len(views),
            "notReady": sum(1 for v in views if v["ready"] is False),
            "components": sum(v["counts"]["components"] for v in views),
            "componentsShort": sum(v["counts"]["componentsShort"] for v in views),
            "pods": sum(v["counts"]["pods"] for v in views),
            "pending": sum(v["counts"]["pending"] for v in views),
            "crashLooping": sum(v["counts"]["crashLooping"] for v in views),
        },
    }
