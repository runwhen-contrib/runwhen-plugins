"""Reading the cluster for k8s-slinky-health (the only I/O besides k8s.py and project.py)."""

from k8s_slinky_health.common import target
from k8s_slinky_health.errors import RwError
from k8s_slinky_health.k8s import failure, run_unchecked, scoped
from k8s_slinky_health.pods import pod_ready, pod_view
from k8s_slinky_health.project import POD, WORKLOAD, Projection, kubectl_projected

SKILL = "k8s-slinky-health"
NAMESPACE, STATEFULSET = "kubernetes/namespace", "kubernetes/statefulset"
GROUP = "slinky.slurm.net"
# Status and the few spec fields reported; spec.extraConf and the key references are not read.
CR = Projection(
    strings=("metadata.name", "metadata.uid", "spec.clusterName", "spec.controllerRef.name"),
    values=("spec.replicas", "status"),
)
CONTROLLER_CONTAINER = "slurmctld"


def namespace_target(ctx):
    """The namespace the tasks read. The skill applies to the StatefulSet the slurm-operator creates for a
    Controller (`app.kubernetes.io/name: slurmctld`), so that is its namespace; a namespace target (a
    local run) is that namespace."""
    rtype, name = target(ctx, SKILL, (NAMESPACE, STATEFULSET))
    if rtype == NAMESPACE:
        return name
    namespace = getattr(ctx.resource, "namespace", None)
    if not namespace:
        segments = (getattr(ctx.resource, "path", None) or "").strip("/").split("/")
        namespace = segments[segments.index("namespaces") + 1] if "namespaces" in segments[:-1] else None
    if not namespace:
        raise RwError("invalid_input", f"{SKILL}: the StatefulSet target names no namespace")
    return namespace


def load_crs(ctx, namespace, plural, required=False):
    """The namespace's Slinky objects of one kind; None when forbidden (reported). Without the
    slinky.slurm.net API: `dependency` when required, else []."""
    def read():
        return kubectl_projected(ctx, CR, "-n", namespace, "get", f"{plural}.{GROUP}", many=True)["items"]

    if required:
        try:
            return read()
        except RwError as exc:
            if exc.code == "dependency":
                raise RwError("dependency", "the cluster has no slinky.slurm.net API: the Slinky slurm-operator is not installed") from None
            raise
    items, state = scoped(ctx, plural, f"grant list on {plural} ({GROUP}) in {namespace}", read, absent_ok=True)
    return [] if state == "absent" else items


def load_workloads(ctx, namespace):
    out = []
    for resource in ("statefulsets.apps", "deployments.apps"):
        out += kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", resource, many=True)["items"]
    return out


def load_pods(ctx, namespace):
    return sorted(kubectl_projected(ctx, POD, "-n", namespace, "get", "pods", many=True)["items"], key=lambda p: p["metadata"]["name"])


def controller_pod(pods):
    """The first ready pod that runs slurmctld (Slinky's <controller>-controller-0)."""
    for p in pods:
        if pod_ready(p) and any(c.get("name") == CONTROLLER_CONTAINER for c in (p.get("spec") or {}).get("containers") or []):
            return p
    names = [p["metadata"]["name"] for p in pods if any(c.get("name") == CONTROLLER_CONTAINER for c in (p.get("spec") or {}).get("containers") or [])]
    if names:
        raise RwError("unreachable", f"no slurmctld pod is ready ({', '.join(names)})")
    raise RwError("not_found", "no pod in this namespace runs slurmctld: target the namespace of the Slinky Controller")


def scontrol(ctx, namespace, pod, *args, timeout=30):
    """stdout of `scontrol <args>` in the slurmctld container. A failure to run, or slurmctld not
    answering (exit code non-zero), raises with scontrol's own message."""
    argv = ["kubectl", "-n", namespace, "exec", pod["metadata"]["name"], "-c", CONTROLLER_CONTAINER, "--", "scontrol", *args]
    result = run_unchecked(ctx, argv, timeout)
    if result.returncode:
        err = failure(argv, result)
        code = "unreachable" if "unable to contact slurm controller" in err.message.lower() else err.code
        raise RwError(code, f"scontrol {' '.join(args)}: {err.message}"[:1024])
    return result.stdout


def pod_index(pods):
    """{pod name: {pod, k8sNode, ready, gpus}}: Slinky registers each slurmd under its pod's name."""
    out = {}
    for p in pods:
        v = pod_view(p)
        out[v["name"]] = {"pod": v["name"], "k8sNode": v["node"], "ready": v["ready"], "gpus": v["gpus"]}
    return out
