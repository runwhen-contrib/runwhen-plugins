"""k8s-dynamo-health: graph components, NIM services, NATS endpoints and log patterns."""

from k8s_dynamo_health import dynamo, logs
from k8s_dynamo_health.errors import RwError
from k8s_dynamo_health.inputs import workload_ref

import pytest


def graph(name, uid):
    return {"metadata": {"name": name, "uid": uid}, "spec": {"backendFramework": "vllm"},
            "status": {"state": "successful", "conditions": [{"type": "Ready", "status": "True"}]}}


def dcd(name, service, ctype, replicas, owner=None, label=None, available="True"):
    meta = {"name": name, "uid": f"u-{name}"}
    if owner:
        meta["ownerReferences"] = [{"kind": "DynamoGraphDeployment", "uid": owner}]
    if label:
        meta["labels"] = {dynamo.GRAPH_LABEL: label}
    return {"metadata": meta, "spec": {"serviceName": service, "componentType": ctype, "replicas": replicas, "resources": {"limits": {"gpu": "4"}}},
            "status": {"conditions": [{"type": "Available", "status": available}]}}


def deploy(name, desired, ready):
    return {"kind": "Deployment", "metadata": {"name": name, "namespace": "inference"}, "spec": {"replicas": desired, "selector": {"matchLabels": {"app": name}}},
            "status": {"replicas": desired, "readyReplicas": ready, "unavailableReplicas": desired - ready}}


def pod(name, app, ready=True, waiting=None, node="gpu03", sched=None, restarts=0):
    cs = {"name": "main", "restartCount": restarts, "state": {"waiting": {"reason": waiting}} if waiting else {"running": {}}}
    if restarts:
        cs["lastState"] = {"terminated": {"reason": "Error", "exitCode": 1, "finishedAt": "2026-12-14T23:00:00Z"}}
    conds = [{"type": "Ready", "status": "True" if ready else "False"}] + ([sched] if sched else [])
    return {"metadata": {"name": name, "labels": {"app": app}}, "spec": {"nodeName": node, "containers": [{"name": "main", "resources": {"limits": {"nvidia.com/gpu": "4"}}}]},
            "status": {"phase": "Pending" if sched else "Running", "conditions": conds, "containerStatuses": [cs]}}


def test_components_are_assigned_by_owner_then_label_then_longest_name():
    g1, g2 = graph("llama70b", "g1"), graph("llama70b-disagg", "g2")
    dcds = [dcd("llama70b-disagg-frontend", "Frontend", "frontend", 2), dcd("llama70b-frontend", "Frontend", "frontend", 1),
            dcd("x", "Decode", "decode", 1, owner="g1"), dcd("y", "Decode", "decode", 1, label="llama70b-disagg"),
            dcd("llama70b-z", "Z", "worker", 1, owner="other-graph-uid")]
    mine = dynamo.assign_components([g1, g2], dcds)
    assert sorted(d["metadata"]["name"] for d in mine["llama70b-disagg"]) == ["llama70b-disagg-frontend", "y"]
    assert sorted(d["metadata"]["name"] for d in mine["llama70b"]) == ["llama70b-frontend", "x"]


def test_a_crash_looping_and_a_pending_decode_replica():
    g = graph("llama70b-disagg", "g")
    d = dcd("llama70b-disagg-vllmdecodeworker", "VllmDecodeWorker", "decode", 2)
    pods = [pod("w-0", "llama70b-disagg-vllmdecodeworker"),
            pod("w-1", "llama70b-disagg-vllmdecodeworker", False, "CrashLoopBackOff", restarts=8),
            pod("w-2", "llama70b-disagg-vllmdecodeworker", False, node=None,
                sched={"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": "1 Insufficient nvidia.com/gpu"})]
    v = dynamo.graph_view(g, [d], [deploy("llama70b-disagg-vllmdecodeworker", 3, 1)], pods, "nvidia.com/gpu")
    comp = v["components"][0]
    assert comp["gpusPerReplica"] == 4 and comp["available"] is True and comp["workload"]["unavailable"] == 2
    assert comp["counts"] == {"pods": 3, "ready": 1, "pending": 1, "crashLooping": 1, "restarts": 8}
    assert comp["pods"][0]["name"] in ("w-1", "w-2")  # not ready first
    crash = next(p for p in comp["pods"] if p["name"] == "w-1")
    assert crash["lastTermination"] == {"container": "main", "reason": "Error", "exitCode": 1, "finishedAt": "2026-12-14T23:00:00Z"}
    pend = next(p for p in comp["pods"] if p["name"] == "w-2")
    assert pend["unschedulable"]["message"] == "1 Insufficient nvidia.com/gpu" and pend["gpus"] == 4
    assert v["counts"]["componentsShort"] == 1  # 1 ready pod of 2 desired replicas
    assert v["ready"] is True and v["state"] == "successful"


def test_nim_service_with_its_cache():
    svc = {"metadata": {"name": "chat", "uid": "s"}, "spec": {"image": {"repository": "nvcr.io/nim/meta/x", "tag": "1.14.0"}, "replicas": 1,
                                                              "resources": {"limits": {"nvidia.com/gpu": "1"}}, "storage": {"nimCache": {"name": "chat"}}},
           "status": {"state": "Failed", "conditions": [{"type": "Ready", "status": "False"}, {"type": "Failed", "status": "True", "message": "image pull"}],
                      "model": {"name": "x", "clusterEndpoint": "chat.nim:8000"}}}
    caches = [{"metadata": {"name": "chat"}, "status": {"state": "Ready", "pvc": "chat-pvc", "profiles": [{"name": "p1"}],
                                                        "conditions": [{"type": "NIM_CACHE_READY", "status": "True"}]}}]
    v = dynamo.nim_view(svc, caches, [deploy("chat", 1, 0)], [pod("chat-0", "chat", False)], "nvidia.com/gpu")
    assert v["image"] == "nvcr.io/nim/meta/x:1.14.0" and v["ready"] is False and v["failed"] is True
    assert v["failedCondition"]["message"] == "image pull" and v["gpusPerReplica"] == 1
    assert v["cache"] == {"name": "chat", "found": True, "state": "Ready", "ready": True, "readyCondition": v["cache"]["readyCondition"], "pvc": "chat-pvc", "profiles": ["p1"]}
    v = dynamo.nim_view(svc, [], [], [], "nvidia.com/gpu")
    assert v["cache"]["found"] is False and v["workload"] is None and v["pods"] == []


def test_nats_endpoints_count_each_pod_once():
    slices = [{"endpoints": [{"targetRef": {"name": "nats-0"}, "conditions": {"ready": True}}, {"targetRef": {"name": "nats-1"}, "conditions": {"ready": False}}],
               "ports": [{"name": "client", "port": 4222}]},
              {"endpoints": [{"targetRef": {"name": "nats-0"}, "conditions": {"ready": True}}], "ports": [{"name": "client", "port": 4222}]}]
    assert dynamo.endpoint_counts(slices) == (1, 1, ["client:4222"])
    assert dynamo.nats_view("dynamo-system", "nats", None, [], None, True, "nvidia.com/gpu")["found"] is False
    assert dynamo.nats_view("dynamo-system", "nats", None, [], None, False, "nvidia.com/gpu")["found"] is None


def test_log_patterns_count_categories_and_redact_the_sample():
    pats = logs.compile_patterns(logs.DEFAULT_PATTERNS)
    text = "\n".join([
        '2026-12-14T23:37:00.000000000Z "l"="error"|"m"="nats: Authorization Violation"|"nats"="nats://user:s3cr3t@nats:4222" token=abcdef123456',
        "2026-12-14T23:37:01.000000000Z KV event stream disconnected; prefix index is stale",
        "2026-12-14T23:37:02.000000000Z RuntimeError: CUDA error: unspecified launch failure",
        "2026-12-14T23:37:03.000000000Z NCCL WARN Cuda failure 'unknown error'",
        "2026-12-14T23:37:04.000000000Z prefill complete; KV blocks transferred via NIXL (slow) ucx_retries=12",
        "2026-12-14T23:37:05.000000000Z busy threshold exceeded; rejecting request status=503",
        "2026-12-14T23:37:06.000000000Z all fine, 200 OK",
    ])
    lines, found = logs.scan(text, pats)
    assert lines == 7
    assert {k: v["count"] for k, v in found.items()} == {"nats_auth": 1, "kv_events": 1, "cuda": 1, "nccl": 1, "nixl": 1, "overload": 1}
    assert "abcdef123456" not in found["nats_auth"]["lastLine"] and found["nats_auth"]["lastSeen"] == "2026-12-14T23:37:00.000000000Z"
    totals = {}
    logs.merge(totals, "epp", "epp-0", found)
    logs.merge(totals, "epp", "epp-1", found)
    assert totals[("epp", "cuda")]["count"] == 2 and totals[("epp", "cuda")]["pods"] == ["epp-0", "epp-1"]
    assert logs.compile_patterns({"bad": "("})[0][1] is None


def test_workload_reference_input():
    assert workload_ref("statefulset/dynamo-platform-nats") == ("statefulsets.apps", "dynamo-platform-nats")
    assert workload_ref("") is None
    for bad in ("pod/x", "deployment/", "deployment/Bad_Name"):
        with pytest.raises(RwError):
            workload_ref(bad)
