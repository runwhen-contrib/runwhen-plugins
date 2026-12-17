"""Reading the cluster for k8s-cilium-health (the only I/O besides k8s.py and project.py)."""

from k8s_cilium_health.common import target
from k8s_cilium_health.errors import RwError
from k8s_cilium_health.inputs import object_name
from k8s_cilium_health.k8s import kubectl_json, run_unchecked, scoped, failure, MESSAGE_LIMIT
from k8s_cilium_health.pods import pod_ready
from k8s_cilium_health.project import POD, WORKLOAD, Projection, kubectl_projected

SKILL = "k8s-cilium-health"
CONNECTION, NAMESPACE, DAEMONSET = "kubernetes/connection", "kubernetes/namespace", "kubernetes/daemonset"
CNPS = "ciliumnetworkpolicies.cilium.io"
CCNPS = "ciliumclusterwidenetworkpolicies.cilium.io"
CEPS = "ciliumendpoints.cilium.io"
CIDR_GROUPS = "ciliumcidrgroups.cilium.io"
# What policies reads of a CiliumEndpoint: its identity labels, state, enforcement and address.
CEP = Projection(
    strings=("metadata.name", "metadata.namespace", "status.state"),
    values=("status.identity", "status.policy", "status.networking.addressing"),
)


def policy_target(ctx, namespace=""):
    """(type, namespace or None). The skill applies to the Cilium agent DaemonSet (`k8s-app: cilium`):
    that target, like the connection, means every namespace unless the `namespace` input names one.
    A namespace target (a local run) is that namespace, and a `namespace` input naming another is
    invalid_input."""
    rtype, name = target(ctx, SKILL, (CONNECTION, NAMESPACE, DAEMONSET))
    wanted = object_name(namespace, "namespace")
    if rtype == NAMESPACE:
        if wanted and wanted != name:
            raise RwError("invalid_input", f"namespace {wanted!r} is not the target namespace {name!r}")
        return rtype, name
    return rtype, wanted


def load_policies(ctx, namespace):
    """CNPs (the namespace's, or all), CCNPs, CiliumEndpoints and CIDR groups.

    A missing cilium.io API (Cilium not installed) is `dependency`. CCNPs and CIDR groups are
    cluster-scoped: a namespace-scoped identity still gets the namespace's CNPs, and those two are
    None with a permission_denied error.
    """
    scope = ("-n", namespace) if namespace else ("-A",)
    cnps = kubectl_json(ctx, "get", CNPS, *scope)["items"]
    ccnps, _ = scoped(
        ctx,
        "ciliumclusterwidenetworkpolicies",
        "grant list on ciliumclusterwidenetworkpolicies (cilium.io) through a ClusterRole",
        lambda: kubectl_json(ctx, "get", CCNPS)["items"],
    )
    ceps, _ = scoped(
        ctx,
        "ciliumendpoints",
        "grant list on ciliumendpoints (cilium.io)",
        lambda: kubectl_projected(ctx, CEP, "get", CEPS, *scope, many=True)["items"],
    )
    groups, _ = scoped(
        ctx,
        "ciliumcidrgroups",
        "grant list on ciliumcidrgroups (cilium.io) through a ClusterRole",
        lambda: kubectl_json(ctx, "get", CIDR_GROUPS)["items"],
        absent_ok=True,
    )
    return cnps, ccnps, ceps, groups


# -------------------------------------------------------------- agents ----


def load_daemonset(ctx, settings):
    return kubectl_projected(
        ctx,
        WORKLOAD,
        "-n",
        settings.cilium_namespace,
        "get",
        "daemonsets.apps",
        settings.agent_daemon_set,
    )


def selector_arg(selector):
    """`kubectl -l` text of a DaemonSet's matchLabels (Cilium's chart uses k8s-app=cilium)."""
    labels = (selector or {}).get("matchLabels") or {}
    if not labels:
        raise RwError("invalid_input", "the agent DaemonSet has no matchLabels selector")
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def load_agent_pods(ctx, settings, daemonset, node=None):
    """The agent pods (by the DaemonSet's selector), sorted by name; only `node`'s when given."""
    pods = kubectl_projected(
        ctx,
        POD,
        "-n",
        settings.cilium_namespace,
        "get",
        "pods",
        "-l",
        selector_arg((daemonset.get("spec") or {}).get("selector")),
        many=True,
    )["items"]
    if node:
        pods = [p for p in pods if (p.get("spec") or {}).get("nodeName") == node]
    return sorted(pods, key=lambda p: p["metadata"]["name"])


def first_ready(pods):
    for p in pods:
        if pod_ready(p):
            return p
    return None


def optional_deployment(ctx, settings, name):
    """A Deployment next to the agents (cilium-operator, hubble-relay): its document, or None when
    it does not exist or cannot be read (reported)."""
    doc, _ = scoped(
        ctx,
        f"deployments/{name}",
        f"grant get on deployments in {settings.cilium_namespace}",
        lambda: kubectl_projected(
            ctx, WORKLOAD, "-n", settings.cilium_namespace, "get", "deployments.apps", name
        ),
        missing_ok=True,
    )
    return doc


def agent_exec(ctx, settings, pod, args, timeout):
    """Run `args` in the pod's agent container; (stdout, None) or (None, RwError)."""
    argv = [
        "kubectl",
        "-n",
        settings.cilium_namespace,
        "exec",
        pod["metadata"]["name"],
        "-c",
        settings.agent_container,
        "--",
        *args,
    ]
    result = run_unchecked(ctx, argv, timeout)
    if result.returncode:
        return None, failure(argv, result)
    return result.stdout, None


def exec_error(exc, what):
    """An RwError for a failed exec, its message cut, naming what ran."""
    return RwError(exc.code, f"{what}: {exc.message}"[:MESSAGE_LIMIT])
