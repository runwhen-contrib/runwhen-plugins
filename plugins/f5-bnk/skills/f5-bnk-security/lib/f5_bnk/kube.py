"""kubectl access for the f5-bnk skills: every call goes through ctx.run so fixtures replay it.

Reads are `kubectl get <plural>.<group> -o json` with fully qualified resource names, so a CRD of
another vendor that shares a plural (`certificates`, `licenses`) can never answer.
"""

import json

from f5_bnk.errors import RwError

MESSAGE_LIMIT = 1024

# (code, substrings of lower-cased stderr); first match wins. "absent" is not a D64 code: it
# means the cluster does not serve the resource type (the CRD is not installed) and callers turn
# it into `applicable: false` or a `dependency` error.
_CLASSES = (
    ("absent", ("the server doesn't have a resource type", "no matches for kind")),
    (
        "dependency",
        (
            "executable file not found",
            "container not found",
            "is not valid for pod",
            "unable to upgrade connection: container",
            "command terminated with exit code",
        ),
    ),
    (
        "permission_denied",
        (
            "forbidden",
            "cannot get",
            "cannot list",
            "cannot create",
            "cannot watch",
            "unauthorized",
            "must be logged in",
        ),
    ),
    ("not_found", ("notfound", "not found")),
    (
        "unreachable",
        (
            "unable to connect",
            "i/o timeout",
            "connection refused",
            "was refused - did you specify the right host",
            "no such host",
            "x509",
            "tls:",
            "tls handshake",
            "connection reset",
        ),
    ),
    ("timeout", ("deadline exceeded", "timed out", "timeout")),
    ("rate_limited", ("429", "too many requests")),
)


def classify(returncode, stderr):
    """The D64 code (or "absent") for a failed kubectl call."""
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
    """stdout of `kubectl <args>`; a failure raises RwError with a D64 code (absent -> dependency)."""
    argv = ["kubectl", *args]
    result = run(ctx, argv)
    if result.returncode:
        stderr = (result.stderr or "").strip()
        code = classify(result.returncode, stderr)
        raise RwError(
            "dependency" if code == "absent" else code,
            f"kubectl {' '.join(args[:6])} exited {result.returncode}: {stderr[:MESSAGE_LIMIT]}",
            details={"absent": code == "absent"},
        )
    return result.stdout or ""


def kubectl_json(ctx, *args):
    """The parsed JSON document of `kubectl <args> -o json`."""
    out = kubectl(ctx, *args, "-o", "json")
    try:
        return json.loads(out)
    except ValueError as exc:
        raise RwError("internal", f"kubectl returned output that is not JSON: {exc}") from None


def _absent(exc):
    details = getattr(exc, "details", None) or {}
    return bool(details.get("absent"))


def where(namespace):
    """kubectl namespace arguments: one namespace, or every namespace when empty."""
    return ["-n", namespace] if namespace else ["-A"]


def list_items(ctx, resource, namespace="", *, selector=None, scope=None, required=False):
    """(items, state) of `kubectl get <resource> [-n ns|-A] [-l selector] -o json`.

    state is "ok"; "absent" (the cluster does not serve the type: its CRD is not installed); or
    "denied" (forbidden: recorded with ctx.error as permission_denied scoped to `scope` or the
    resource, items empty). With `required`, absent and denied raise instead. Every other
    failure (unreachable, timeout, bad output) raises.
    """
    args = ["get", resource, *where(namespace)]
    if selector:
        args += ["-l", selector]
    try:
        doc = kubectl_json(ctx, *args)
    except RwError as exc:
        if _absent(exc):
            if required:
                raise RwError(
                    "dependency",
                    f"the cluster does not serve {resource}: is its CRD installed?",
                    scope=scope or resource,
                ) from None
            return [], "absent"
        if exc.code == "permission_denied" and not required:
            ctx.error(
                "permission_denied",
                f"not allowed to list {resource}: {exc.message}"[:MESSAGE_LIMIT],
                scope=scope or resource,
                hint=f"grant list on {resource}"
                + (f" in namespace {namespace}" if namespace else " (cluster-wide)"),
            )
            return [], "denied"
        raise
    items = doc.get("items") if isinstance(doc, dict) else None
    if items is None and isinstance(doc, dict) and doc.get("kind") not in (None, "List"):
        items = [doc]
    return list(items or []), "ok"


def get_item(ctx, resource, name, namespace="", *, scope=None):
    """(object, state) of one named object: state ok | not_found | absent | denied."""
    args = ["get", resource, name] + (["-n", namespace] if namespace else [])
    try:
        return kubectl_json(ctx, *args), "ok"
    except RwError as exc:
        if _absent(exc):
            return None, "absent"
        if exc.code == "not_found":
            return None, "not_found"
        if exc.code == "permission_denied":
            ctx.error(
                "permission_denied",
                f"not allowed to get {resource} {name}: {exc.message}"[:MESSAGE_LIMIT],
                scope=scope or resource,
            )
            return None, "denied"
        raise


def meta(obj):
    """(namespace, name) of a Kubernetes object."""
    m = (obj or {}).get("metadata") or {}
    return m.get("namespace") or "", m.get("name") or ""


def key(obj):
    """'namespace/name' (or 'name' for a cluster-scoped object)."""
    ns, name = meta(obj)
    return f"{ns}/{name}" if ns else name


def annotations(obj):
    return ((obj or {}).get("metadata") or {}).get("annotations") or {}


def labels(obj):
    return ((obj or {}).get("metadata") or {}).get("labels") or {}


def selector_matches(selector, pod_labels):
    """Whether a label selector ({matchLabels, matchExpressions} or a plain map) picks the labels."""
    if not isinstance(selector, dict):
        return False
    match_labels = selector.get("matchLabels")
    exprs = selector.get("matchExpressions") or []
    if match_labels is None and not exprs:
        match_labels = {k: v for k, v in selector.items() if isinstance(v, str)}
    for k, v in (match_labels or {}).items():
        if pod_labels.get(k) != v:
            return False
    for e in exprs:
        k, op, vals = e.get("key"), e.get("operator"), e.get("values") or []
        have = k in pod_labels
        if op == "In" and (not have or pod_labels[k] not in vals):
            return False
        if op == "NotIn" and have and pod_labels[k] in vals:
            return False
        if op == "Exists" and not have:
            return False
        if op == "DoesNotExist" and have:
            return False
    return bool(match_labels) or bool(exprs)


def pod_ready(pod):
    """True when the pod's Ready condition is True."""
    for c in ((pod or {}).get("status") or {}).get("conditions") or []:
        if c.get("type") == "Ready":
            return c.get("status") == "True"
    return False


def container_states(pod):
    """Per container: name, ready, restarts, state, reason, last termination reason and exit code."""
    out = []
    statuses = {s.get("name"): s for s in ((pod.get("status") or {}).get("containerStatuses") or [])}
    for c in (pod.get("spec") or {}).get("containers") or []:
        s = statuses.get(c.get("name")) or {}
        state = s.get("state") or {}
        kind = next(iter(state), None)
        last = (s.get("lastState") or {}).get("terminated") or {}
        out.append(
            {
                "name": c.get("name"),
                "image": c.get("image"),
                "ready": bool(s.get("ready")),
                "restarts": int(s.get("restartCount") or 0),
                "state": kind,
                "reason": (state.get(kind) or {}).get("reason") if kind else None,
                "lastTerminationReason": last.get("reason"),
                "lastExitCode": last.get("exitCode"),
                "lastFinishedAt": last.get("finishedAt"),
            }
        )
    return out


def selector_arg(selector):
    """A kubectl -l string for a label selector, or None when it can't be expressed simply."""
    if not isinstance(selector, dict):
        return None
    parts = [f"{k}={v}" for k, v in sorted((selector.get("matchLabels") or {}).items())]
    for e in selector.get("matchExpressions") or []:
        k, op, vals = e.get("key"), e.get("operator"), e.get("values") or []
        if op == "In":
            parts.append(f"{k} in ({','.join(vals)})")
        elif op == "NotIn":
            parts.append(f"{k} notin ({','.join(vals)})")
        elif op == "Exists":
            parts.append(k)
        elif op == "DoesNotExist":
            parts.append(f"!{k}")
        else:
            return None
    return ",".join(parts) or None


def deployment_pods(ctx, namespace, prefixes, *, scope=None):
    """[(deployment, [pods])] for the Deployments in `namespace` whose name starts with one of
    `prefixes`, each with the pods its own spec.selector picks."""
    deps, _ = list_items(ctx, "deployments.apps", namespace, scope=scope or f"deployments/{namespace}")
    out = []
    for d in sorted((d for d in deps if meta(d)[1].startswith(tuple(prefixes))), key=lambda d: meta(d)[1]):
        sel = selector_arg(((d.get("spec") or {}).get("selector")) or {})
        pods = []
        if sel:
            pods, _ = list_items(ctx, "pods", namespace, selector=sel, scope=f"pods/{namespace}")
        out.append((d, sorted(pods, key=lambda p: meta(p)[1])))
    return out


def deployment_counts(d):
    st = (d or {}).get("status") or {}
    return {"name": meta(d)[1], "namespace": meta(d)[0], "replicas": st.get("replicas"),
            "readyReplicas": st.get("readyReplicas") or 0, "updatedReplicas": st.get("updatedReplicas"),
            "unavailableReplicas": st.get("unavailableReplicas") or 0}
