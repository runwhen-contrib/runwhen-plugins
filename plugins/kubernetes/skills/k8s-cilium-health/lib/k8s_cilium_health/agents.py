"""The Cilium agents: `cilium-dbg status` parsed into facts (pure).

The text format is the one `cilium-dbg status` (and `cilium status` before 1.15) prints, one
`Key:   value` line per subsystem (docs.cilium.io "Troubleshooting", "cilium-dbg status"). Lines the
parser does not know are ignored; a field a version does not print is null.
"""

import re

from k8s_cilium_health.common import trunc

_FRACTION = re.compile(r"(\d+)\s*/\s*(\d+)")


def _fields(text):
    fields = {}
    for line in (text or "").splitlines():
        if not line or line[0].isspace() or ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields.setdefault(key.strip(), value.strip())
    return fields


def _state(value):
    """The first word of a subsystem line ('Ok', 'Warning', 'Failure', 'Disabled', ...)."""
    if value is None:
        return None
    word = value.split()[0] if value.split() else ""
    return word.rstrip(",") or None


def _fraction(value):
    m = _FRACTION.search(value or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def parse_status(text):
    """The facts of one agent's `cilium-dbg status` output."""
    f = _fields(text)
    cilium = f.get("Cilium")
    version = None
    if cilium:
        parts = cilium.split()
        version = parts[1] if len(parts) > 1 else None
    healthy, total = _fraction(f.get("Controller Status"))
    reachable, nodes = _fraction(f.get("Cluster health"))
    ipam_used, ipam_total = _fraction(f.get("IPAM"))
    hubble = f.get("Hubble")
    flows = re.search(r"Current/Max Flows:\s*([\d,]+)/([\d,]+)", hubble or "")
    modules = f.get("Modules Health") or ""
    mod = {k.lower(): int(v) for k, v in re.findall(r"(Stopped|Degraded|OK)\((\d+)\)", modules)}
    return {
        "cilium": _state(cilium),
        "version": version,
        "kubernetes": _state(f.get("Kubernetes")),
        "kvstore": _state(f.get("KVStore")),
        "kubeProxyReplacement": _state(f.get("KubeProxyReplacement")),
        "healthDaemon": _state(f.get("Cilium health daemon")),
        "proxy": _state(f.get("Proxy Status")),
        "hubble": _state(hubble),
        "hubbleFlows": None
        if not flows
        else {"current": int(flows.group(1).replace(",", "")), "max": int(flows.group(2).replace(",", ""))},
        "controllers": None if healthy is None else {"healthy": healthy, "total": total},
        "allControllersHealthy": None if healthy is None else healthy == total,
        "clusterHealth": None if reachable is None else {"reachable": reachable, "nodes": nodes},
        "allNodesReachable": None if reachable is None else reachable == nodes,
        "ipam": None if ipam_used is None else {"allocated": ipam_used, "total": ipam_total},
        "modules": {"stopped": mod.get("stopped"), "degraded": mod.get("degraded"), "ok": mod.get("ok")}
        if mod
        else None,
        "encryption": _state(f.get("Encryption")),
        "parsedFields": len(f),
    }


def problem_free(status):
    """Whether nothing in the parsed status says otherwise: every printed state Ok (or Disabled),
    every controller healthy, every node reachable, no degraded module. A fact for ordering and
    counting, not a verdict on the cluster."""
    if status is None:
        return None
    states = [status[k] for k in ("cilium", "kubernetes", "healthDaemon", "hubble") if status.get(k)]
    if any(s.lower() not in ("ok", "disabled") for s in states):
        return False
    if status.get("allControllersHealthy") is False or status.get("allNodesReachable") is False:
        return False
    return not ((status.get("modules") or {}).get("degraded") or 0)


def error_entry(exc):
    message, _ = trunc(getattr(exc, "message", str(exc)))
    return {"code": getattr(exc, "code", "internal"), "message": message}
