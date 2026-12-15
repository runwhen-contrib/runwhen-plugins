"""Reading the cluster for k8s-dynamo-health (the only I/O besides k8s.py and project.py)."""

from k8s_dynamo_health.common import target
from k8s_dynamo_health.errors import RwError
from k8s_dynamo_health.k8s import kubectl_json, run_unchecked, scoped, error_text, classify
from k8s_dynamo_health.project import POD, WORKLOAD, Projection, kubectl_projected

SKILL = "k8s-dynamo-health"
NAMESPACE = "kubernetes/namespace"
DGDS = "dynamographdeployments.nvidia.com"
DCDS = "dynamocomponentdeployments.nvidia.com"
NIMSERVICES = "nimservices.apps.nvidia.com"
NIMCACHES = "nimcaches.apps.nvidia.com"

# Status and the few spec fields the tasks report: a graph's spec also holds env and pod overrides,
# which are never read.
GRAPH = Projection(
    strings=("metadata.name", "metadata.uid", "spec.backendFramework"), values=("status",)
)
COMPONENT = Projection(
    strings=("metadata.name", "metadata.uid", "spec.serviceName", "spec.componentType"),
    values=("metadata.labels", "metadata.ownerReferences", "spec.replicas", "spec.resources", "status"),
)
NIM = Projection(
    strings=("metadata.name", "metadata.uid"),
    values=("spec.image", "spec.replicas", "spec.resources", "spec.storage.nimCache", "spec.nodeSelector", "status"),
)
CACHE = Projection(strings=("metadata.name",), values=("status",))


def namespace_target(ctx):
    return target(ctx, SKILL, (NAMESPACE,))[1]


def load_crd(ctx, projection, resource, namespace, what):
    try:
        return kubectl_projected(ctx, projection, "-n", namespace, "get", resource, many=True)["items"]
    except RwError as exc:
        if exc.code == "dependency":
            raise RwError("dependency", f"the cluster has no {what} API: its operator is not installed") from None
        raise


def load_workloads(ctx, namespace, kind="deployments.apps"):
    return kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", kind, many=True)["items"]


def load_pods(ctx, namespace):
    return kubectl_projected(ctx, POD, "-n", namespace, "get", "pods", many=True)["items"]


def load_nats(ctx, ref):
    """(namespace, name, StatefulSet or None, pods, EndpointSlices or None, readable) of
    `<namespace>/<name>`. Any part that cannot be read is reported (scope nats) and left None;
    readable is False when the StatefulSet itself could not be read."""
    namespace, _, name = (ref or "").partition("/")
    if not namespace or not name:
        return None
    hint = f"grant get on statefulsets and list on pods and endpointslices in {namespace}"
    sts, state = scoped(
        ctx,
        "nats",
        hint,
        lambda: kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", "statefulsets.apps", name),
        missing_ok=True,
    )
    pods, slices = [], None
    if sts is not None:
        pods, _ = scoped(ctx, "nats", hint, lambda: load_pods(ctx, namespace))
        slices, _ = scoped(
            ctx,
            "nats",
            hint,
            lambda: kubectl_json(
                ctx, "-n", namespace, "get", "endpointslices.discovery.k8s.io", "-l", f"kubernetes.io/service-name={name}"
            )["items"],
        )
    return namespace, name, sts, pods or [], slices, state != "denied"


def read_log(ctx, namespace, pod, container, tail, previous, timeout):
    """(log text, None) or (None, (code, message)) for one container's log."""
    argv = ["kubectl", "-n", namespace, "logs", pod, "-c", container, "--tail", str(tail), "--timestamps"]
    if previous:
        argv.append("--previous")
    result = run_unchecked(ctx, argv, timeout)
    if result.returncode:
        return None, (classify(result.returncode, result.stderr), error_text(result))
    return result.stdout, None
