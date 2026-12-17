# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_gpu_operator_health.budget import Budget
from k8s_gpu_operator_health.common import cap, setting_int, trunc
from k8s_gpu_operator_health.errors import RwError
from k8s_gpu_operator_health.fetch import (
    gpu_target,
    load_daemonset,
    load_namespace_pods,
    load_nodes,
    pod_exec,
    selector_arg,
)
from k8s_gpu_operator_health.gpu import SMI_FIELDS, parse_smi
from k8s_gpu_operator_health.pods import pod_ready

EXEC_SECONDS = 30
BUDGET_SECONDS = 100  # inside the task's 120s timeout
ARGS = ["nvidia-smi", f"--query-gpu={','.join(SMI_FIELDS)}", "--format=csv,noheader,nounits"]


def main(ctx, all_nodes=False):
    budget = Budget(BUDGET_SECONDS)
    node = gpu_target(ctx, all_nodes)
    settings = ctx.settings
    max_nodes = setting_int(settings, "max_nodes", 1, 1000)
    ns = settings.operator_namespace
    ds = load_daemonset(ctx, ns, settings.driver_daemon_set)
    if ds is None:
        raise RwError(
            "not_found",
            f"no DaemonSet {settings.driver_daemon_set} in {ns}: the driver is not managed by the "
            "operator (preinstalled); set driverDaemonSet and nvidiaSmiContainer to another operand "
            "whose container has nvidia-smi",
        )
    pods = load_namespace_pods(ctx, ns, node, selector_arg(ds))
    if node and not pods:
        raise RwError("not_found", f"no {settings.driver_daemon_set} pod runs on node {node!r}")
    labels = {n["metadata"]["name"]: (n["metadata"].get("labels") or {}) for n in load_nodes(ctx, node)}
    nodes, asked = [], 0
    for pod in pods:
        name, where = pod["metadata"]["name"], (pod.get("spec") or {}).get("nodeName")
        count = labels.get(where, {}).get("nvidia.com/gpu.count")
        entry = {"node": where, "pod": name, "queried": False, "exitCode": None,
                 "expectedGpus": int(count) if count and count.isdigit() else None, "gpuCount": None,
                 "unreachableCount": None, "gpus": [], "unreachable": [], "otherOutput": [], "error": None}
        nodes.append(entry)
        if not pod_ready(pod) or asked >= max_nodes:
            continue
        asked += 1
        try:
            result, err = pod_exec(ctx, pod, settings.nvidia_smi_container, ARGS, budget.timeout(EXEC_SECONDS))
        except RwError as exc:
            result, err = None, exc
        if err is not None:
            entry["error"] = {"code": err.code, "message": trunc(err.message)[0]}
            ctx.error(err.code, f"nvidia-smi in {name}: {err.message}"[:1024], scope=f"pods/{name}")
            continue
        gpus, unreachable, other = parse_smi(result.stdout)
        entry.update(queried=True, exitCode=result.returncode, gpus=gpus, unreachable=unreachable,
                     otherOutput=other, gpuCount=len(gpus), unreachableCount=len(unreachable))
    if pods and not any(n["queried"] for n in nodes) and any(n["error"] for n in nodes):
        first = next(n["error"] for n in nodes if n["error"])
        raise RwError(first["code"], first["message"])
    nodes.sort(key=lambda n: (not n["unreachableCount"], not n["otherOutput"], n["queried"], n["node"] or ""))
    return {
        "nodes": cap(nodes, settings.max_items),
        "counts": {
            "pods": len(pods),
            "queried": sum(1 for n in nodes if n["queried"]),
            "gpus": sum(n["gpuCount"] or 0 for n in nodes),
            "unreachableGpus": sum(n["unreachableCount"] or 0 for n in nodes),
            "nodesWithUnreachableGpus": sum(1 for n in nodes if n["unreachableCount"]),
        },
    }
