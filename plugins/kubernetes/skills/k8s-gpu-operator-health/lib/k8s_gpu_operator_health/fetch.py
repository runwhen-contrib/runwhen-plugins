"""Reading the cluster for k8s-gpu-operator-health (the only I/O besides k8s.py and project.py)."""

from k8s_gpu_operator_health.common import target
from k8s_gpu_operator_health.errors import RwError
from k8s_gpu_operator_health.gpu import COMPONENTS
from k8s_gpu_operator_health.k8s import MESSAGE_LIMIT, failure, run_unchecked, scoped
from k8s_gpu_operator_health.project import NODE, POD, WORKLOAD, Projection, kubectl_projected
from runwhen_capability import RwError as SdkError

SKILL = "k8s-gpu-operator-health"
CONNECTION, NODE_TYPE = "kubernetes/connection", "kubernetes/node"
CLUSTER_POLICIES = "clusterpolicies.nvidia.com"
NVIDIA_DRIVERS = "nvidiadrivers.nvidia.com"
ACTIVE = "status.phase!=Succeeded,status.phase!=Failed"

# Only the status and each operand's enabled flag and version: a ClusterPolicy's spec also holds
# operand env and repository credentials' names, which are not read.
CLUSTER_POLICY = Projection(
    strings=("metadata.name",) + tuple(f"spec.{c}.version" for c in COMPONENTS),
    values=("status",) + tuple(f"spec.{c}.enabled" for c in COMPONENTS),
)
DRIVER = Projection(strings=("metadata.name", "spec.driverType", "spec.version"), values=("status",))
# What gpu-nodes reads of every pod: where it runs, its phase and scheduling condition, and its
# containers' limits.
GPU_POD = Projection(
    strings=("metadata.name", "metadata.namespace", "spec.nodeName", "status.phase"),
    values=("status.conditions",),
    containers="spec.containers",
)


def gpu_target(ctx, all_nodes=False):
    """The node name for a node target, None for the cluster. The skill applies to GPU nodes
    (`nvidia.com/gpu.present: "true"`, which the GPU Operator sets), so `all_nodes` is how a run on a
    node asks the cluster-wide question; a connection target (a local run) is the cluster too."""
    if not isinstance(all_nodes, bool):
        raise RwError("invalid_input", f"allNodes must be true or false, got {all_nodes!r}")
    node = target(ctx, SKILL, (CONNECTION, NODE_TYPE))[1]
    return None if all_nodes else node


def load_cluster_policies(ctx):
    """Every ClusterPolicy (normally one). No nvidia.com ClusterPolicy API: `dependency`."""
    try:
        return kubectl_projected(ctx, CLUSTER_POLICY, "get", CLUSTER_POLICIES, many=True)["items"]
    except RwError as exc:
        if exc.code == "dependency":
            raise RwError(
                "dependency",
                "the cluster has no ClusterPolicy API (nvidia.com): the GPU Operator is not installed",
            ) from None
        raise


def load_drivers(ctx):
    """NVIDIADriver objects: (items, state); state 'absent' when the CRD is not installed."""
    return scoped(
        ctx,
        "nvidiadrivers",
        "grant list on nvidiadrivers (nvidia.com) through a ClusterRole",
        lambda: kubectl_projected(ctx, DRIVER, "get", NVIDIA_DRIVERS, many=True)["items"],
        absent_ok=True,
    )


def load_daemonsets(ctx, namespace):
    return kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", "daemonsets.apps", many=True)["items"]


def load_deployment(ctx, namespace, name):
    doc, _ = scoped(
        ctx,
        f"deployments/{name}",
        f"grant get on deployments in {namespace}",
        lambda: kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", "deployments.apps", name),
        missing_ok=True,
    )
    return doc


def load_namespace_pods(ctx, namespace, node=None, selector=None):
    args = ["-n", namespace, "get", "pods"]
    if selector:
        args += ["-l", selector]
    if node:
        args += ["--field-selector", f"spec.nodeName={node}"]
    pods = kubectl_projected(ctx, POD, *args, many=True)["items"]
    return sorted(pods, key=lambda p: p["metadata"]["name"])


def load_nodes(ctx, node=None):
    if node:
        return [kubectl_projected(ctx, NODE, "get", "nodes", node)]
    return kubectl_projected(ctx, NODE, "get", "nodes", many=True)["items"]


def load_active_pods(ctx):
    return kubectl_projected(ctx, GPU_POD, "get", "pods", "-A", "--field-selector", ACTIVE, many=True)["items"]


def selector_arg(daemonset):
    labels = ((daemonset.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
    if not labels:
        raise RwError("invalid_input", f"DaemonSet {daemonset['metadata']['name']} has no matchLabels selector")
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def load_daemonset(ctx, namespace, name):
    """One DaemonSet, or None when it does not exist (raises on any other failure)."""
    try:
        return kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", "daemonsets.apps", name)
    except RwError as exc:
        if exc.code == "not_found":
            return None
        raise


def pod_exec(ctx, pod, container, args, timeout):
    """(completed process, None) or (None, RwError) for a command that could not run at all."""
    argv = ["kubectl", "-n", pod["metadata"]["namespace"], "exec", pod["metadata"]["name"], "-c", container, "--", *args]
    result = run_unchecked(ctx, argv, timeout)
    return result, (failure(argv, result) if result.returncode and not (result.stdout or "").strip() else None)


def proxy_metrics(ctx, pod, port, path, timeout):
    """GET the exporter's metrics through the API server's pod proxy (no redirect is followed):
    (body, None) for a 200, (None, RwError) otherwise."""
    name, ns = pod["metadata"]["name"], pod["metadata"]["namespace"]
    try:
        raw = ctx.k8s_proxy_get(ns, "pods", name, port, path, timeout=timeout)
    except SdkError as exc:
        return None, RwError(exc.code, f"{name}: {exc.message}"[:MESSAGE_LIMIT])
    if raw.get("status") != 200:
        return None, RwError("dependency", f"{name} answered HTTP {raw.get('status')} on {path}")
    if raw.get("truncated"):
        return None, RwError("internal", f"{name}: the metrics page was larger than 4 MiB and was cut")
    return raw.get("body") or "", None
