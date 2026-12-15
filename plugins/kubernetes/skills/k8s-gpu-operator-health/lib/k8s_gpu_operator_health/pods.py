"""Pure views of pods and workloads (projected documents in, plain facts out)."""

from k8s_gpu_operator_health.common import nested, trunc

GPU = "nvidia.com/gpu"


def pod_ready(pod):
    for c in (pod.get("status") or {}).get("conditions") or []:
        if c.get("type") == "Ready":
            return c.get("status") == "True"
    return False


def _quantity(value):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def gpu_limit(pod_or_template, resource=GPU):
    """GPUs the containers ask for (limits; extended resources must have limit == request)."""
    containers = ((pod_or_template.get("spec") or {}).get("containers")) or []
    return sum(_quantity(((c.get("resources") or {}).get("limits") or {}).get(resource)) for c in containers)


def _scheduled(pod):
    for c in (pod.get("status") or {}).get("conditions") or []:
        if c.get("type") == "PodScheduled":
            return c
    return None


def pod_view(pod, resource=GPU):
    """Name, node, phase, readiness, restarts, why a container waits or last ended, and why the pod
    is not scheduled, as facts."""
    status = pod.get("status") or {}
    statuses = status.get("containerStatuses") or []
    waiting, last = None, None
    for cs in statuses:
        state = cs.get("state") or {}
        if waiting is None and state.get("waiting"):
            message, _ = trunc((state["waiting"] or {}).get("message"))
            waiting = {
                "container": cs.get("name"),
                "reason": (state["waiting"] or {}).get("reason"),
                "message": message,
            }
        term = (cs.get("lastState") or {}).get("terminated")
        if last is None and term:
            last = {
                "container": cs.get("name"),
                "reason": term.get("reason"),
                "exitCode": term.get("exitCode"),
                "finishedAt": term.get("finishedAt"),
            }
    sched = _scheduled(pod)
    unschedulable = None
    if sched and sched.get("status") == "False":
        message, _ = trunc(sched.get("message"))
        unschedulable = {"reason": sched.get("reason"), "message": message}
    meta = pod.get("metadata") or {}
    return {
        "name": meta.get("name"),
        "node": (pod.get("spec") or {}).get("nodeName"),
        "phase": status.get("phase"),
        "ready": pod_ready(pod),
        "restarts": sum(int(cs.get("restartCount") or 0) for cs in statuses),
        "crashLooping": any(
            ((cs.get("state") or {}).get("waiting") or {}).get("reason") == "CrashLoopBackOff"
            for cs in statuses
        ),
        "waiting": waiting,
        "lastTermination": last,
        "unschedulable": unschedulable,
        "gpus": gpu_limit(pod, resource),
        "deleting": bool(meta.get("deletionTimestamp")),
    }


def pod_counts(views):
    return {
        "pods": len(views),
        "ready": sum(1 for v in views if v["ready"]),
        "pending": sum(1 for v in views if v["phase"] == "Pending"),
        "crashLooping": sum(1 for v in views if v["crashLooping"]),
        "restarts": sum(v["restarts"] for v in views),
    }


def pod_sort_key(view):
    """Not ready first, then most restarts, then name: the cut keeps the pods worth reading."""
    return (view["ready"], -view["restarts"], view["name"] or "")


def workload_view(obj):
    """Replica counts of a Deployment, StatefulSet or DaemonSet, and its images."""
    if obj is None:
        return None
    status = obj.get("status") or {}
    meta = obj.get("metadata") or {}
    kind = obj.get("kind")
    view = {"kind": kind, "name": meta.get("name"), "namespace": meta.get("namespace")}
    if kind == "DaemonSet":
        view.update(
            desired=status.get("desiredNumberScheduled", 0),
            current=status.get("currentNumberScheduled", 0),
            ready=status.get("numberReady", 0),
            updated=status.get("updatedNumberScheduled", 0),
            available=status.get("numberAvailable", 0),
            unavailable=status.get("numberUnavailable", 0),
            misscheduled=status.get("numberMisscheduled", 0),
        )
    else:
        view.update(
            desired=(obj.get("spec") or {}).get("replicas"),
            current=status.get("replicas", 0),
            ready=status.get("readyReplicas", 0),
            updated=status.get("updatedReplicas", 0),
            available=status.get("availableReplicas", 0),
            unavailable=status.get("unavailableReplicas", 0),
        )
    template = ((obj.get("spec") or {}).get("template") or {}).get("spec") or {}
    view["images"] = nested(sorted({c["image"] for c in template.get("containers") or [] if c.get("image")}))
    return view


def owned_by_uid(obj, uid):
    return any(ref.get("uid") == uid for ref in (obj.get("metadata") or {}).get("ownerReferences") or [])
