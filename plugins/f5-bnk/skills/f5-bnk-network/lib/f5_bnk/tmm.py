"""Finding TMM pods and running read-only debug commands in their sidecars.

TMM runs as DaemonSet `f5-tmm` (DPU / daemon-set mode) or Deployment `f5-tmm`, pods labelled
`app=f5-tmm`. Containers named in the docs' commands: `f5-tmm` (TMM), `debug` (tmctl, bdt_cli,
configview, ...), `f5-tmm-routing` (OcNOS: cmlsh).
"""

from f5_bnk.errors import RwError
from f5_bnk.kube import MESSAGE_LIMIT, classify, list_items, meta, run
from f5_bnk.text import cut

TMM_SELECTOR = "app=f5-tmm"
DEBUG_CONTAINER = "debug"
ROUTING_CONTAINER = "f5-tmm-routing"
TMM_CONTAINER = "f5-tmm"


def tmm_pods(ctx, namespace="", pod="", *, required=True):
    """TMM pods (label app=f5-tmm) in `namespace` or every namespace, sorted by node then name.

    `pod` narrows to one pod by name. No TMM pod at all is `not_found` when required.
    """
    pods, state = list_items(ctx, "pods", namespace, selector=TMM_SELECTOR, scope="pods", required=required)
    if pod:
        pods = [p for p in pods if meta(p)[1] == pod]
        if not pods and required:
            raise RwError("not_found", f"no TMM pod named {pod!r} (label {TMM_SELECTOR})"
                          + (f" in namespace {namespace}" if namespace else ""))
    if not pods and required and state == "ok":
        raise RwError("not_found", f"no TMM pod (label {TMM_SELECTOR})"
                      + (f" in namespace {namespace}" if namespace else " in any namespace"))
    return sorted(pods, key=lambda p: ((p.get("spec") or {}).get("nodeName") or "", meta(p)[1]))


def node_of(pod):
    return (pod.get("spec") or {}).get("nodeName")


def is_running(pod):
    return ((pod.get("status") or {}).get("phase")) == "Running"


def exec_in(ctx, namespace, pod, container, command):
    """(stdout, error) of `kubectl exec -n ns pod -c container -- <command...>`.

    error is None or (code, message): a missing tool or container is `dependency`, a command that
    exits non-zero is `dependency` naming its exit status, forbidden exec is `permission_denied`.
    """
    argv = ["kubectl", "exec", "-n", namespace, pod, "-c", container, "--", *command]
    result = run(ctx, argv)
    if result.returncode:
        stderr = (result.stderr or "").strip()
        code = classify(result.returncode, stderr)
        if code in ("absent", "internal"):
            code = "dependency"
        detail = stderr or (result.stdout or "").strip()
        return result.stdout or "", (code, cut(f"{' '.join(command[:4])} in {pod}/{container} exited "
                                               f"{result.returncode}: {detail}", MESSAGE_LIMIT))
    return result.stdout or "", None
