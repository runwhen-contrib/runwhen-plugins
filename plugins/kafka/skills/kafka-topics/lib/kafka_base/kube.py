"""kubectl for the kafka skills: the target StatefulSet's broker pods, and Kafka's own CLIs run in one of them with
`kubectl exec` (no shell). Every call goes through ctx.run, so fixtures record and replay it.

The scripts are on the PATH in Bitnami's image (/opt/bitnami/kafka/bin); Apache's image and Strimzi's keep them in
/opt/kafka/bin, off the PATH. A tool that is not found on the PATH is tried there.
"""

import json

from kafka_base.errors import RwError
from kafka_base.text import cut

MESSAGE_LIMIT = 1024
BIN_DIRS = ("", "/opt/kafka/bin/", "/opt/bitnami/kafka/bin/")
TARGET_TYPE = "kubernetes/statefulset"
POD_FIELDS = (
    'jsonpath={range .items[*]}{.metadata.name}{"\\t"}{.status.phase}{"\\t"}'
    '{.status.conditions[?(@.type=="Ready")].status}{"\\t"}{.spec.nodeName}{"\\t"}'
    '{.spec.containers[*].name}{"\\n"}{end}'
)

# (code, substrings of lower-cased stderr); first match wins.
_CLASSES = (
    ("absent", ("executable file not found", "no such file or directory")),
    ("dependency", ("container not found", "is not valid for pod", "unable to upgrade connection: container",
                    "does not have a host assigned", "cannot exec into a container in a completed pod")),
    ("permission_denied", ("forbidden", "cannot get", "cannot list", "cannot create", "unauthorized",
                           "must be logged in")),
    ("not_found", ("notfound", "not found")),
    ("unreachable", ("unable to connect", "i/o timeout", "connection refused", "no such host", "x509", "tls:",
                     "connection reset", "was refused - did you specify the right host")),
    ("timeout", ("deadline exceeded", "timed out", "timeout")),
)


def classify(returncode, stderr):
    """The D64 code (or "absent": the image has no such program) for a failed kubectl call."""
    text = (stderr or "").lower()
    if returncode == 124:
        return "timeout"
    for code, needles in _CLASSES:
        if any(n in text for n in needles):
            return code
    if returncode in (126, 127):
        return "dependency"
    return "internal"


def run(ctx, argv):
    """ctx.run(argv) without raising on a non-zero exit (we classify it ourselves)."""
    try:
        return ctx.run(argv, check=False)
    except TypeError:  # pragma: no cover - a ctx.run without `check`
        return ctx.run(argv)


def kubectl(ctx, *args):
    """stdout of `kubectl <args>`; a failure raises RwError with a D64 code."""
    result = run(ctx, ["kubectl", *args])
    if result.returncode:
        stderr = (result.stderr or "").strip()
        code = classify(result.returncode, stderr)
        raise RwError("dependency" if code == "absent" else code,
                      cut(f"kubectl {' '.join(args[:6])} exited {result.returncode}: {stderr}", MESSAGE_LIMIT))
    return result.stdout or ""


def target(ctx):
    """(namespace, name) of the StatefulSet this skill runs on."""
    resource = getattr(ctx, "resource", None)
    rtype = getattr(resource, "type", None)
    path = getattr(resource, "path", None) or ""
    if rtype not in (None, "", TARGET_TYPE) and "/statefulsets/" not in path:
        raise RwError("invalid_input", f"the kafka skills run on a Kafka StatefulSet, not {rtype!r}")
    namespace, name = getattr(resource, "namespace", None), getattr(resource, "name", None)
    if not namespace or not name:
        parts = path.split("/")
        if "statefulsets" in parts and "namespaces" in parts:
            namespace = parts[parts.index("namespaces") + 1]
            name = parts[parts.index("statefulsets") + 1]
    if not namespace or not name:
        raise RwError("invalid_input", "the target has no namespace and name: run this on a Kafka StatefulSet")
    return namespace, name


def selector(ctx, namespace, name):
    """The StatefulSet's matchLabels as a `kubectl -l` selector."""
    raw = kubectl(ctx, "-n", namespace, "get", "statefulsets.apps", name, "-o", "jsonpath={.spec.selector.matchLabels}")
    try:
        labels = json.loads(raw) if raw.strip() else {}
    except ValueError:
        raise RwError("internal", f"the StatefulSet's selector is not JSON: {cut(raw, 200)}") from None
    if not labels:
        raise RwError("invalid_input", f"StatefulSet {namespace}/{name} has no matchLabels to find its pods by")
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def parse_pods(text):
    """Rows of POD_FIELDS: name, phase, ready, node, containers."""
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        cells = line.split("\t") + [""] * 5
        out.append({"name": cells[0], "phase": cells[1], "ready": cells[2] == "True", "node": cells[3] or None,
                    "containers": cells[4].split()})
    return sorted(out, key=lambda p: p["name"])


def broker_pod(ctx, namespace, name, pod="", container=""):
    """(pod, container, pods): the broker to run in (`pod`, else the first Running and Ready one) and every pod."""
    pods = parse_pods(kubectl(ctx, "-n", namespace, "get", "pods", "-l", selector(ctx, namespace, name), "-o",
                              POD_FIELDS))
    if not pods:
        raise RwError("not_found", f"StatefulSet {namespace}/{name} has no pods")
    if pod:
        chosen = next((p for p in pods if p["name"] == pod), None)
        if chosen is None:
            raise RwError("not_found", f"no pod {pod!r} in StatefulSet {namespace}/{name}")
    else:
        chosen = next((p for p in pods if p["phase"] == "Running" and p["ready"]), None) or \
            next((p for p in pods if p["phase"] == "Running"), None)
        if chosen is None:
            raise RwError("unreachable", f"no broker pod of {namespace}/{name} is Running")
    use = container or (chosen["containers"][0] if chosen["containers"] else "")
    if container and container not in chosen["containers"]:
        raise RwError("invalid_input", f"pod {chosen['name']} has no container {container!r} "
                                       f"(has: {', '.join(chosen['containers'])})")
    return chosen, use, pods


def exec_tool(ctx, namespace, pod, container, tool, args, ok_codes=(0,)):
    """(stdout, stderr) of `kubectl exec -n ns pod -c container -- <tool> <args>`, trying BIN_DIRS for the tool.

    A tool missing everywhere is `dependency`; a non-zero exit is `dependency` with the tool's own message.
    """
    last = None
    for prefix in BIN_DIRS:
        argv = ["kubectl", "exec", "-n", namespace, pod, "-c", container, "--", prefix + tool, *args]
        result = run(ctx, argv)
        stderr = result.stderr or ""
        if result.returncode not in ok_codes:
            code = classify(result.returncode, stderr)
            if code == "absent":
                last = stderr.strip()
                continue
            detail = (stderr.strip() or (result.stdout or "").strip())
            raise RwError("dependency" if code in ("internal",) else code,
                          cut(f"{tool} in {pod}/{container} exited {result.returncode}: {detail}", MESSAGE_LIMIT),
                          scope=f"pod/{namespace}/{pod}")
        return result.stdout or "", stderr
    raise RwError("dependency", cut(f"{tool} is not in pod {pod}/{container} (looked on the PATH and in "
                                    f"{', '.join(d for d in BIN_DIRS if d)}): {last}", MESSAGE_LIMIT),
                  scope=f"pod/{namespace}/{pod}")
