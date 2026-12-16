# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_dynamo_health.common import cap
from k8s_dynamo_health.dynamo import nim_view
from k8s_dynamo_health.errors import RwError
from k8s_dynamo_health.fetch import (
    CACHE,
    NIM,
    NIMCACHES,
    NIMSERVICES,
    load_crd,
    load_pods,
    load_workloads,
    namespace_target,
)
from k8s_dynamo_health.inputs import object_name
from k8s_dynamo_health.k8s import scoped
from k8s_dynamo_health.project import kubectl_projected


def main(ctx, name=""):
    wanted = object_name(name, "name")
    namespace = namespace_target(ctx)
    settings = ctx.settings
    services = load_crd(ctx, NIM, NIMSERVICES, namespace, "NIMService (apps.nvidia.com)")
    if wanted:
        services = [s for s in services if s["metadata"].get("name") == wanted]
        if not services:
            raise RwError("not_found", f"no NIMService {wanted!r} in namespace {namespace}")
    caches, workloads, pods = [], [], []
    if services:
        caches, _ = scoped(
            ctx,
            "nimcaches",
            f"grant list on nimcaches (apps.nvidia.com) in {namespace}",
            lambda: kubectl_projected(ctx, CACHE, "-n", namespace, "get", NIMCACHES, many=True)["items"],
            absent_ok=True,
        )
        workloads = load_workloads(ctx, namespace)
        pods = load_pods(ctx, namespace)
    views = [nim_view(s, caches or [], workloads, pods, settings.gpu_resource) for s in services]
    views.sort(key=lambda v: (v["ready"] is not False, not v["failed"], v["name"] or ""))
    return {
        "services": cap(views, settings.max_items),
        "counts": {
            "services": len(views),
            "notReady": sum(1 for v in views if v["ready"] is not True),
            "failed": sum(1 for v in views if v["failed"]),
            "cachesNotReady": sum(1 for v in views if v["cache"] and v["cache"]["ready"] is not True),
            "pods": sum(v["counts"]["pods"] for v in views),
            "crashLooping": sum(v["counts"]["crashLooping"] for v in views),
            "gpusRequested": sum((v["gpusPerReplica"] or 0) * (v["desiredReplicas"] or 0) for v in views),
        },
    }
