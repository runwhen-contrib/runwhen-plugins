"""Hubble's dropped flows, grouped (pure).

Input is the output of `hubble observe --verdict DROPPED -o json`: one JSON object per line,
`{"flow": {...}, "node_name": ..., "time": ...}` (docs.cilium.io "Inspecting Network Flows with
the CLI"; the flow fields are the observer API's Flow message: verdict, drop_reason_desc,
traffic_direction, IP, l4, source/destination endpoints, source_names/destination_names).
Lines that are not flows (lost events, node status) are counted, not grouped.
"""

import json

from k8s_cilium_health.common import nested

SAMPLE = 5


def _port_proto(flow):
    l4 = flow.get("l4") or {}
    for proto in ("TCP", "UDP", "SCTP"):
        if proto in l4:
            return (l4[proto] or {}).get("destination_port"), proto
    if "ICMPv4" in l4 or "ICMPv6" in l4:
        return None, "ICMPv4" if "ICMPv4" in l4 else "ICMPv6"
    return None, None


def _peer(ep, ip, names):
    """(group key, view) of one side of a flow: a pod by its workload, else an address."""
    ep = ep or {}
    workloads = ep.get("workloads") or []
    workload = workloads[0].get("name") if workloads else None
    namespace = ep.get("namespace") or None
    pod = ep.get("pod_name") or None
    labels = ep.get("labels") or []
    reserved = sorted(lbl.split(":", 1)[1] for lbl in labels if str(lbl).startswith("reserved:"))
    key = (namespace, workload or pod, None if pod else ip, tuple(reserved) if not pod else ())
    return key, {
        "namespace": namespace,
        "workload": workload,
        "identity": ep.get("identity"),
        "reserved": reserved or None,
        "names": nested(names or [], SAMPLE) or None,
        "pods": [],
        "ips": [],
        "_pod": pod,
        "_ip": ip,
    }


def parse_lines(text):
    """(flows, lines that were not flows)."""
    flows, other = [], 0
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            other += 1
            continue
        flow = doc.get("flow") if isinstance(doc, dict) else None
        if isinstance(flow, dict):
            flows.append(flow)
        else:
            other += 1
    return flows, other


def group_drops(flows, max_items):
    """(groups, byReason): DROPPED flows grouped by reason, direction, source, destination,
    destination port and protocol, most frequent first, with first and last time seen."""
    groups, by_reason = {}, {}
    for f in flows:
        if f.get("verdict") not in (None, "DROPPED"):
            continue
        reason = f.get("drop_reason_desc") or str(f.get("drop_reason") or "UNKNOWN")
        by_reason[reason] = by_reason.get(reason, 0) + 1
        ip = f.get("IP") or {}
        skey, src = _peer(f.get("source"), ip.get("source"), f.get("source_names"))
        dkey, dst = _peer(f.get("destination"), ip.get("destination"), f.get("destination_names"))
        port, proto = _port_proto(f)
        direction = f.get("traffic_direction")
        key = (reason, direction, skey, dkey, port, proto)
        g = groups.get(key)
        when = f.get("time")
        if g is None:
            g = groups[key] = {
                "reason": reason,
                "direction": direction,
                "protocol": proto,
                "port": port,
                "count": 0,
                "firstSeen": when,
                "lastSeen": when,
                "nodes": [],
                "source": src,
                "destination": dst,
            }
        g["count"] += 1
        if when and (g["firstSeen"] is None or when < g["firstSeen"]):
            g["firstSeen"] = when
        if when and (g["lastSeen"] is None or when > g["lastSeen"]):
            g["lastSeen"] = when
        node = f.get("node_name")
        if node and node not in g["nodes"] and len(g["nodes"]) < SAMPLE:
            g["nodes"].append(node)
        for side, view in (("source", src), ("destination", dst)):
            target = g[side]
            if view["_pod"] and view["_pod"] not in target["pods"] and len(target["pods"]) < SAMPLE:
                target["pods"].append(view["_pod"])
            if view["_ip"] and view["_ip"] not in target["ips"] and len(target["ips"]) < SAMPLE:
                target["ips"].append(view["_ip"])
    out = sorted(groups.values(), key=lambda g: (-g["count"], g["reason"], str(g["lastSeen"])))
    for g in out:
        for side in ("source", "destination"):
            g[side].pop("_pod", None)
            g[side].pop("_ip", None)
            g[side]["pods"] = g[side]["pods"] or None
    reasons = sorted(({"reason": r, "count": n} for r, n in by_reason.items()), key=lambda x: (-x["count"], x["reason"]))
    return out[: int(max_items)], reasons


def since_arg(seconds):
    """A Go duration hubble accepts for --since: whole hours, minutes or seconds."""
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"
