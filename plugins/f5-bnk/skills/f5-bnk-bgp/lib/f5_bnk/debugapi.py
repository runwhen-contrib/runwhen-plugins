"""BNK's Debug API (ops.f5net.com/v1alpha1, the aggregated server f5-toda-kal): what `kubectl f5ops get
tmms`, `kubectl get ll` and `kubectl f5ops qkview list` read.

F5's docs name the resources (tmms, tmms/exec, gslbs, gslbs/exec, loglevels, qkviews) and the RBAC roles
f5-ops-admin, f5-ops-operator and f5-ops-tenant, but show no `get tmms` output. The TMM fields read here
(status.bgp, cpuUtilization, clientsideConnections, dpuOffload, selfIPs) are read defensively: any of them
may be missing, and a missing one is null, never a default. LogLevel spec.containers[] {name, level,
nostdout} follows F5's "Dynamic Log Level" page; Qkview spec and status follow the qkview-for-kubernetes page.
"""

import re

from f5_bnk.kube import annotations, meta

TMMS = "tmms.ops.f5net.com"
LOGLEVELS = "loglevels.ops.f5net.com"
QKVIEWS = "qkviews.ops.f5net.com"
VERBOSE = ("DEBUG", "TRACE")
_PCT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*%?\s*$")


def _percent(v):
    if isinstance(v, (int, float)):
        return float(v)
    m = _PCT.match(str(v)) if v is not None else None
    return float(m.group(1)) if m else None


def tmm_view(obj):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    st = obj.get("status") or {}
    bgp = st.get("bgp") or {}
    neighbors = [{"address": n.get("address"), "remoteAs": n.get("remoteAS", n.get("remoteAs")), "state": n.get("state")}
                 for n in bgp.get("neighbors") or [] if isinstance(n, dict)]
    offload = st.get("dpuOffload") or {}
    return {
        "namespace": ns,
        "name": name,
        "pod": spec.get("podName") or name,
        "node": spec.get("nodeName"),
        "device": spec.get("deviceID"),
        "phase": st.get("phase"),
        "ready": st.get("ready"),
        "version": st.get("version"),
        "podIp": st.get("podIP"),
        "selfIps": st.get("selfIPs") or [],
        "cpuPercent": _percent(st.get("cpuUtilization")),
        "clientsideConnections": st.get("clientsideConnections"),
        "bgpSummary": bgp.get("summary"),
        "bgpNeighbors": neighbors,
        "bgpNotEstablished": [n["address"] for n in neighbors if n["state"] != "Established"],
        "hwOffload": offload.get("hwOffload"),
        "flowEntriesOffloaded": offload.get("flowEntriesOffloaded"),
        "lastUpdated": st.get("lastUpdated"),
    }


def tmm_facts(views, cpu_high):
    cpus = [v["cpuPercent"] for v in views if v["cpuPercent"] is not None]
    return {
        "tmms": len(views),
        "tmmsWithBgpDown": [v["name"] for v in views if v["bgpNotEstablished"]],
        "tmmsWithoutHwOffload": [v["name"] for v in views if v["hwOffload"] is False],
        "tmmsCpuHigh": [v["name"] for v in views if v["cpuPercent"] is not None and v["cpuPercent"] >= cpu_high],
        "tmmsWithoutClientConnections": [v["name"] for v in views if v["clientsideConnections"] == 0],
        "cpuSpread": round(max(cpus) - min(cpus), 1) if cpus else None,
    }


def loglevel_view(obj):
    ns, name = meta(obj)
    containers = [{"name": c.get("name"), "level": (c.get("level") or "").upper() or None, "nostdout": c.get("nostdout")}
                  for c in ((obj.get("spec") or {}).get("containers") or []) if isinstance(c, dict)]
    return {"namespace": ns, "pod": name, "containers": containers,
            "verbose": [c["name"] for c in containers if c["level"] in VERBOSE],
            "summary": (obj.get("status") or {}).get("summary")}


def qkview_view(obj):
    _, name = meta(obj)
    spec = obj.get("spec") or {}
    st = obj.get("status") or {}
    return {
        "id": name,
        "createdAt": (obj.get("metadata") or {}).get("creationTimestamp"),
        "requestedBy": annotations(obj).get("ops.f5net.com/requested-by"),
        "filename": spec.get("filename"),
        "description": spec.get("description"),
        "namespace": spec.get("namespace"),
        "podPatterns": spec.get("podPatterns") or [],
        "phase": st.get("phase"),
        "progress": st.get("progress"),
        "message": st.get("message"),
        "size": st.get("size"),
        "artifact": st.get("artifact"),
    }
