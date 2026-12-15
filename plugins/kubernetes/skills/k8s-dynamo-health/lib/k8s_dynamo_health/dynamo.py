"""Pure facts about NVIDIA Dynamo graphs, NIM services and their pods.

Sources: the Dynamo Kubernetes operator's CRDs (nvidia.com/v1beta1 DynamoGraphDeployment and
DynamoComponentDeployment: docs.nvidia.com/dynamo "Kubernetes" and the operator's API reference)
and the NIM Operator's (apps.nvidia.com/v1alpha1 NIMService and NIMCache:
docs.nvidia.com/nim-operator). A DGD's services become DCDs named <graph>-<service lowercased>,
each run by a Deployment of the same name; a NIMService is run by a Deployment of its own name.
"""

from k8s_dynamo_health.common import condition_of, is_true, matches_selector, nested
from k8s_dynamo_health.pods import pod_counts, pod_sort_key, pod_view, workload_view

GRAPH_LABEL = "nvidia.com/dynamo-graph-deployment-name"


def _meta(obj):
    return obj.get("metadata") or {}


def _int(value):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def assign_components(graphs, dcds):
    """{graph name: its DCDs}. A DCD belongs to the graph that owns it (ownerReference), else to
    the graph its label names, else (an operator that sets neither) to the graph with the longest
    name such that the DCD is named <graph>-<service>."""
    by_uid = {_meta(g).get("uid"): _meta(g).get("name") for g in graphs if _meta(g).get("uid")}
    names = sorted((_meta(g).get("name") for g in graphs), key=lambda n: -len(n or ""))
    out = {n: [] for n in names}
    for d in dcds:
        meta = _meta(d)
        owner = next((by_uid[r["uid"]] for r in meta.get("ownerReferences") or [] if r.get("uid") in by_uid), None)
        label = (meta.get("labels") or {}).get(GRAPH_LABEL)
        if owner is None and label in out:
            owner = label
        if owner is None and label is None and not any(
            r.get("kind") == "DynamoGraphDeployment" for r in meta.get("ownerReferences") or []
        ):
            owner = next((n for n in names if str(meta.get("name") or "").startswith(f"{n}-")), None)
        if owner is not None:
            out[owner].append(d)
    return out


def workload_for(name, uid, workloads):
    """The Deployment (or LeaderWorkerSet-free StatefulSet) named `name` or owned by `uid`."""
    for w in workloads:
        meta = _meta(w)
        if meta.get("name") == name or any(ref.get("uid") == uid for ref in meta.get("ownerReferences") or [] if uid):
            return w
    return None


def pods_for(workload, pods, gpu_resource):
    if workload is None:
        return []
    selector = (workload.get("spec") or {}).get("selector")
    if not selector:
        return []
    return sorted(
        (pod_view(p, gpu_resource) for p in pods if matches_selector(_meta(p).get("labels"), selector)),
        key=pod_sort_key,
    )


def component_view(dcd, workloads, pods, gpu_resource):
    spec = dcd.get("spec") or {}
    meta = _meta(dcd)
    available = condition_of(dcd, "Available")
    limits = ((spec.get("resources") or {}).get("limits")) or {}
    workload = workload_for(meta.get("name"), meta.get("uid"), workloads)
    views = pods_for(workload, pods, gpu_resource)
    return {
        "name": meta.get("name"),
        "service": spec.get("serviceName"),
        "componentType": spec.get("componentType"),
        "desiredReplicas": spec.get("replicas"),
        "gpusPerReplica": _int(limits.get("gpu")) if "gpu" in limits else _int(limits.get(gpu_resource)),
        "available": is_true(available),
        "availableCondition": available,
        "workload": workload_view(workload),
        "pods": nested(views),
        "counts": pod_counts(views),
    }


def graph_view(graph, dcds, workloads, pods, gpu_resource):
    """`dcds` are the graph's own (assign_components)."""
    status = graph.get("status") or {}
    ready = condition_of(graph, "Ready")
    comps = [component_view(d, workloads, pods, gpu_resource) for d in dcds]
    comps.sort(key=lambda c: (c["available"] is not False, c["counts"]["ready"] >= (c["desiredReplicas"] or 0), c["name"] or ""))
    return {
        "name": _meta(graph).get("name"),
        "state": status.get("state"),
        "ready": is_true(ready),
        "readyCondition": ready,
        "backendFramework": (graph.get("spec") or {}).get("backendFramework"),
        "components": comps,
        "counts": {
            "components": len(comps),
            "componentsUnavailable": sum(1 for c in comps if c["available"] is False),
            "componentsShort": sum(1 for c in comps if c["counts"]["ready"] < (c["desiredReplicas"] or 0)),
            "pods": sum(c["counts"]["pods"] for c in comps),
            "ready": sum(c["counts"]["ready"] for c in comps),
            "pending": sum(c["counts"]["pending"] for c in comps),
            "crashLooping": sum(c["counts"]["crashLooping"] for c in comps),
            "restarts": sum(c["counts"]["restarts"] for c in comps),
        },
    }


def endpoint_counts(slices):
    """Ready and not-ready endpoints over a Service's EndpointSlices (an endpoint counted once by
    its target pod or first address)."""
    ready, not_ready = set(), set()
    for s in slices or []:
        for ep in s.get("endpoints") or []:
            key = ((ep.get("targetRef") or {}).get("name")) or ",".join(ep.get("addresses") or [])
            if (ep.get("conditions") or {}).get("ready") is False:
                not_ready.add(key)
            else:
                ready.add(key)
    ports = sorted({f"{p.get('name') or ''}:{p.get('port')}" for s in slices or [] for p in s.get("ports") or []})
    return len(ready), len(not_ready - ready), ports


def nats_view(namespace, name, sts, pods, slices, readable, gpu_resource):
    """found is False when the StatefulSet does not exist, None when it could not be read."""
    if sts is None:
        return {"namespace": namespace, "name": name, "found": False if readable else None, "statefulSet": None, "pods": [],
                "serviceReadyEndpoints": None, "serviceNotReadyEndpoints": None, "servicePorts": []}
    views = pods_for(sts, pods, gpu_resource)
    ready, not_ready, ports = endpoint_counts(slices) if slices is not None else (None, None, [])
    return {
        "namespace": namespace,
        "name": name,
        "found": True,
        "statefulSet": workload_view(sts),
        "pods": nested(views),
        "serviceReadyEndpoints": ready,
        "serviceNotReadyEndpoints": not_ready,
        "servicePorts": ports,
    }


# ----------------------------------------------------------------- NIM ----


def nim_view(svc, caches, workloads, pods, gpu_resource):
    spec = svc.get("spec") or {}
    status = svc.get("status") or {}
    meta = _meta(svc)
    image = spec.get("image") or {}
    ready, failed = condition_of(svc, "Ready"), condition_of(svc, "Failed")
    limits = ((spec.get("resources") or {}).get("limits")) or {}
    cache_name = (((spec.get("storage") or {}).get("nimCache")) or {}).get("name")
    cache = None
    if cache_name:
        obj = next((c for c in caches if _meta(c).get("name") == cache_name), None)
        cstatus = (obj or {}).get("status") or {}
        cready = condition_of(obj, "NIM_CACHE_READY") if obj else None
        cache = {
            "name": cache_name,
            "found": obj is not None,
            "state": cstatus.get("state"),
            "ready": is_true(cready),
            "readyCondition": cready,
            "pvc": cstatus.get("pvc"),
            "profiles": nested(p.get("name") for p in cstatus.get("profiles") or []),
        }
    workload = workload_for(meta.get("name"), meta.get("uid"), workloads)
    views = pods_for(workload, pods, gpu_resource)
    return {
        "name": meta.get("name"),
        "state": status.get("state"),
        "ready": is_true(ready),
        "readyCondition": ready,
        "failed": is_true(failed),
        "failedCondition": failed if is_true(failed) else None,
        "image": f"{image.get('repository')}:{image.get('tag')}" if image.get("repository") else None,
        "model": (status.get("model") or {}).get("name"),
        "clusterEndpoint": (status.get("model") or {}).get("clusterEndpoint"),
        "desiredReplicas": spec.get("replicas"),
        "availableReplicas": status.get("availableReplicas"),
        "gpusPerReplica": _int(limits.get(gpu_resource)),
        "nodeSelector": spec.get("nodeSelector") or None,
        "cache": cache,
        "workload": workload_view(workload),
        "pods": nested(views),
        "counts": pod_counts(views),
    }
