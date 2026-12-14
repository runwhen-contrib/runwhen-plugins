"""L2/L3: Infra, GatewaySettings SNAT pools, IPAM / IPAMRange, the legacy F5SPK* CRs, and whether
the backends' Cilium policies admit each tenant's SNAT range.

Infra (gateway.k8s.f5.com/v1alpha1, one per BNK namespace): ipams[] {name, ipPools[] {cidr |
rangeStart+rangeEnd}}, networks[] {name, type vlan|vxlan, vlan{...} | vxlan{...}}, vrfs[], staticRoutes[],
networkAttachments[]; conditions Accepted, ResolvedRefs, Programmed. GatewaySettings: sourceNATPools[]
{name, ipamRefs[], vrfRef, shared}, ingressConfig.defaultListenerNetwork, egressConfigs[]; status
allocatedListenerAddresses and sourceNATPools[].allocatedIPCount. IPAMRange / IPAM (fic.f5.com/v1)
are written by the CNE controller and read by the F5 IPAM Controller; labels look like
`<ns>_<infra>_ipamConfig_<ipam>_<index>_<family>`.
"""

import re

from f5_bnk.conditions import conditions, not_true, ready_status, status_of
from f5_bnk.kube import annotations, meta
from f5_bnk.nets import covered
from f5_bnk.text import names

INFRAS = "infras.gateway.k8s.f5.com"
GATEWAYSETTINGS = "gatewaysettings.gateway.k8s.f5.com"
EGRESSGATEWAYS = "egressgateways.gateway.k8s.f5.com"
IPAMRANGES = "ipamranges.fic.f5.com"
IPAMS = "ipams.fic.f5.com"
LEGACY = (
    ("F5SPKVlan", "f5-spk-vlans.k8s.f5net.com"),
    ("F5SPKSnatpool", "f5-spk-snatpools.k8s.f5net.com"),
    ("F5SPKStaticRoute", "f5-spk-staticroutes.k8s.f5net.com"),
    ("F5SPKEgress", "f5-spk-egresses.k8s.f5net.com"),
    ("Vrf", "vrfs.k8s.f5net.com"),
    ("Vxlan", "vxlans.k8s.f5net.com"),
)
NADS = "network-attachment-definitions.k8s.cni.cncf.io"
CNPS = "ciliumnetworkpolicies.cilium.io"
CCNPS = "ciliumclusterwidenetworkpolicies.cilium.io"
VXLAN_OVERHEAD = 50


def _pool_cidrs(ipam):
    out = []
    for p in ipam.get("ipPools") or []:
        if p.get("cidr"):
            out.append(p["cidr"])
        elif p.get("rangeStart") and p.get("rangeEnd"):
            out.append(f"{p['rangeStart']}-{p['rangeEnd']}")
    return out


def ipam_label_name(label):
    """The Infra ipam name inside an IPAM label `<ns>_<infra>_ipamConfig_<ipam>_<index>_<family>`."""
    if not isinstance(label, str) or "_ipamConfig_" not in label:
        return None
    tail = label.split("_ipamConfig_", 1)[1]
    m = re.match(r"^(.*?)(?:_\d+)?_(ipv4|ipv6)$", tail)
    return m.group(1) if m else tail


def infra_view(obj, ranges, nads_by_ns):
    """One Infra: networks with their refs resolved, ipams, vrfs, static routes, IPAMRange status."""
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    conds = conditions(obj)
    ipams = {i.get("name"): _pool_cidrs(i) for i in spec.get("ipams") or [] if i.get("name")}
    vrfs = {v.get("name"): v for v in spec.get("vrfs") or [] if v.get("name")}
    attachments = {a.get("name"): names(a.get("networkAttachmentDefinitions"))
                   for a in spec.get("networkAttachments") or [] if a.get("name")}
    net_specs = {n.get("name"): n for n in spec.get("networks") or [] if n.get("name")}
    networks, unresolved = [], []
    for n in spec.get("networks") or []:
        kind = n.get("type")
        body = n.get(kind) or {}
        refs = names(body.get("ipamRefs"))
        missing = [r for r in refs if r not in ipams]
        vrf = (body.get("vrfRef") or {}).get("name")
        entry = {
            "name": n.get("name"),
            "type": kind,
            "mtu": body.get("mtu"),
            "tag": body.get("tag"),
            "vni": body.get("vni"),
            "port": body.get("port"),
            "ipams": refs,
            "cidrs": [c for r in refs for c in ipams.get(r, [])],
            "vrf": vrf,
            "attachment": (body.get("networkAttachmentRef") or {}).get("name"),
            "underlay": (body.get("networkRef") or {}).get("name"),
        }
        if missing:
            unresolved.append({"network": entry["name"], "kind": "ipam", "names": missing})
        if vrf and vrf not in vrfs:
            unresolved.append({"network": entry["name"], "kind": "vrf", "names": [vrf]})
        if entry["attachment"]:
            nads = attachments.get(entry["attachment"])
            if nads is None:
                unresolved.append({"network": entry["name"], "kind": "networkAttachment", "names": [entry["attachment"]]})
            else:
                entry["networkAttachmentDefinitions"] = nads
                present = nads_by_ns.get(ns)
                if present is not None:
                    gone = [d for d in nads if d not in present and d not in nads_by_ns.get("*", set())]
                    if gone:
                        unresolved.append({"network": entry["name"], "kind": "networkAttachmentDefinition", "names": gone})
        if entry["underlay"]:
            under = net_specs.get(entry["underlay"])
            if under is None:
                unresolved.append({"network": entry["name"], "kind": "network", "names": [entry["underlay"]]})
            else:
                under_mtu = (under.get(under.get("type")) or {}).get("mtu")
                entry["underlayMtu"] = under_mtu
                if isinstance(under_mtu, int) and isinstance(entry["mtu"], int):
                    entry["fitsUnderlay"] = entry["mtu"] + VXLAN_OVERHEAD <= under_mtu
        networks.append(entry)
    # IPAMRange status per ipam (the F5 IPAM Controller's view of the same pools).
    range_status = []
    for r in ranges:
        rns, rname = meta(r)
        statuses = {s.get("ipamLabel"): s.get("status") for s in ((r.get("status") or {}).get("ipRangeStatus") or [])}
        for ir in (r.get("spec") or {}).get("ipRanges") or []:
            label = ir.get("ipamLabel")
            ipam = ipam_label_name(label)
            in_infra = ipams.get(ipam)
            range_status.append({
                "ipamRange": f"{rns}/{rname}",
                "ipam": ipam,
                "cidr": ir.get("cidr") or (f"{ir.get('startAddress')}-{ir.get('endAddress')}" if ir.get("startAddress") else None),
                "status": statuses.get(label),
                "matchesInfra": None if in_infra is None else (ir.get("cidr") in in_infra),
            })
    return {
        "namespace": ns,
        "name": name,
        "programmed": status_of(conds, "Programmed"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "networks": networks,
        "ipams": [{"name": k, "cidrs": v} for k, v in ipams.items()],
        "vrfs": [{"name": k, "strictIsolation": v.get("strictIsolation", True)} for k, v in vrfs.items()],
        "staticRoutes": [{"name": s.get("name"), "destinations": s.get("destinations") or ([s["destination"]] if s.get("destination") else []),
                          "nextHop": s.get("nextHop"), "network": (s.get("networkRef") or {}).get("name"),
                          "vrf": (s.get("vrfRef") or {}).get("name")} for s in spec.get("staticRoutes") or []],
        "unresolved": unresolved,
        "ipamRanges": range_status,
        "ipamRangesNotOk": [r for r in range_status if r["status"] not in ("Ok", None)],
        "ipamRangesOutOfSync": [r for r in range_status if r["matchesInfra"] is False],
    }


def infra_ipams(infras):
    """{ipam name: [cidrs]} across Infras (one per BNK namespace, normally one in total)."""
    out = {}
    for i in infras:
        for ipam in (i.get("spec") or {}).get("ipams") or []:
            if ipam.get("name"):
                out.setdefault(ipam["name"], []).extend(_pool_cidrs(ipam))
    return out


def gateway_settings_view(obj, ipams, gateways):
    """One GatewaySettings with its SNAT pools and listener network resolved to CIDRs."""
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    status = obj.get("status") or {}
    conds = conditions(obj)
    allocated = {p.get("name"): p.get("allocatedIPCount") for p in status.get("sourceNATPools") or []}
    unresolved = []
    pools = []
    for p in spec.get("sourceNATPools") or []:
        refs = names(p.get("ipamRefs"))
        missing = [r for r in refs if r not in ipams]
        if missing:
            unresolved.append({"pool": p.get("name"), "kind": "ipam", "names": missing})
        pools.append({
            "name": p.get("name"),
            "ipams": refs,
            "cidrs": [c for r in refs for c in ipams.get(r, [])],
            "vrf": (p.get("vrfRef") or {}).get("name"),
            "shared": p.get("shared"),
            "allocatedIPCount": allocated.get(p.get("name")),
        })
    listener = ((spec.get("ingressConfig") or {}).get("defaultListenerNetwork")) or {}
    lrefs = names(listener.get("ipamRefs"))
    snat_cfg = listener.get("sourceNATConfig") or {}
    snat_ref = (snat_cfg.get("sourceNATPoolRef") or {}).get("name")
    if snat_ref and snat_ref not in {p["name"] for p in pools}:
        unresolved.append({"pool": snat_ref, "kind": "sourceNATPool", "names": [snat_ref]})
    egress = []
    for e in spec.get("egressConfigs") or []:
        cfg = e.get("sourceNATConfig") or {}
        egress.append({"name": e.get("name"), "snatType": cfg.get("type"),
                       "snatPool": (cfg.get("sourceNATPoolRef") or {}).get("name"),
                       "network": (e.get("networkRef") or {}).get("name"),
                       "vrf": (e.get("vrfRef") or {}).get("name"),
                       "hardwareAcceleration": e.get("hardwareAcceleration")})
    used_by = [f"{meta(g)[0]}/{meta(g)[1]}" for g in gateways
               if meta(g)[0] == ns and (((g.get("spec") or {}).get("infrastructure") or {}).get("parametersRef") or {}).get("name") == name]
    return {
        "namespace": ns,
        "name": name,
        "accepted": status_of(conds, "Accepted"),
        "resolvedRefs": status_of(conds, "ResolvedRefs"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "sourceNATPools": pools,
        "listener": {"ipams": lrefs, "cidrs": [c for r in lrefs for c in ipams.get(r, [])],
                     "snatType": snat_cfg.get("type"), "snatPool": snat_ref,
                     "allocatedAddresses": (status.get("ingressConfig") or {}).get("allocatedListenerAddresses") or []},
        "ingressSnatCidrs": next((p["cidrs"] for p in pools if p["name"] == snat_ref), []),
        "egressConfigs": egress,
        "usedByGateways": used_by,
        "unresolved": unresolved,
    }


def ipam_view(obj):
    """One IPAM object: the gateway (or VLAN) it serves and each device's allocation."""
    ns, name = meta(obj)
    ann = annotations(obj)
    allocations = []
    for s in ((obj.get("status") or {}).get("IPStatus") or []):
        allocations.append({"device": s.get("deviceID"), "ip": s.get("ip"), "cidr": s.get("cidrBlock"),
                            "ipam": ipam_label_name(s.get("ipamLabel")), "status": s.get("status")})
    requested = len((obj.get("spec") or {}).get("hostSpecs") or [])
    return {
        "namespace": ns,
        "name": name,
        "gateway": f"{ann['gateway-namespace']}/{ann['gateway-name']}" if ann.get("gateway-name") else None,
        "vlan": ann.get("vlan-name"),
        "requested": requested,
        "allocations": allocations,
        "notOk": [a for a in allocations if a["status"] != "Ok"],
        "missing": max(0, requested - len(allocations)),
    }


def legacy_view(kind, obj):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    conds = conditions(obj)
    keep = {}
    if kind == "F5SPKVlan":
        keep = {k: spec.get(k) for k in ("name", "tag", "mtu", "interfaces", "selfip_v4s", "prefixlen_v4", "vrf", "internal") if k in spec}
    elif kind == "F5SPKSnatpool":
        keep = {"name": spec.get("name"), "addressList": spec.get("addressList"), "vrf": spec.get("vrf"),
                "sharedSnatAddressEnabled": spec.get("sharedSnatAddressEnabled")}
    elif kind == "F5SPKStaticRoute":
        keep = {k: spec.get(k) for k in ("destination", "prefixLen", "gateway", "vrf") if k in spec}
    elif kind == "F5SPKEgress":
        keep = {k: spec.get(k) for k in ("egressSnatpool", "dualStackEnabled", "vlans") if k in spec}
    elif kind == "Vrf":
        keep = {"strictIsolation": spec.get("strictIsolation"), "interconnectVrf": spec.get("interconnectVrf")}
    elif kind == "Vxlan":
        keep = {k: spec.get(k) for k in ("vni", "mtu", "port", "vrf", "evpn", "localIpSubnet", "localIpPrefixlen") if k in spec}
    ready = ready_status(conds)  # the CRD's READY column is the Programmed condition
    return {"kind": kind, "namespace": ns, "name": name, "deprecated": True, "ready": ready,
            "message": next((c.get("message") for c in conds if c.get("type") in ("Programmed", "Ready") and c.get("message")), None),
            "spec": keep, "notTrue": not_true(conds)}


# --- SNAT ranges vs the backends' Cilium policies ---------------------------------------------

def _rule_cidrs(rule):
    cidrs = list(rule.get("fromCIDR") or [])
    for s in rule.get("fromCIDRSet") or []:
        if s.get("cidr"):
            cidrs.append(s["cidr"])
    return cidrs


def policy_cidrs(policy):
    """Ingress source CIDRs a CiliumNetworkPolicy admits, from spec and specs[]."""
    specs = []
    spec = policy.get("spec")
    if isinstance(spec, dict):
        specs.append(spec)
    specs.extend(s for s in policy.get("specs") or [] if isinstance(s, dict))
    out = []
    for s in specs:
        for rule in s.get("ingress") or []:
            out.extend(_rule_cidrs(rule))
    return out


def backend_namespaces(routes, gateway_ns, gateway_name):
    """Namespaces the routes attached to a Gateway send traffic to: their backendRefs' namespaces
    (default: the route's own)."""
    out = set()
    for r in routes:
        rns, _ = meta(r)
        attached = any((p.get("name") == gateway_name and (p.get("namespace") or rns) == gateway_ns)
                       for p in (r.get("spec") or {}).get("parentRefs") or [])
        if not attached:
            continue
        for rule in (r.get("spec") or {}).get("rules") or []:
            for b in rule.get("backendRefs") or []:
                out.add(b.get("namespace") or rns)
    return sorted(out)


def admission(snat_cidrs, backend_ns, cnps):
    """Per backend namespace: the CIDR-based Cilium policies there and whether each SNAT CIDR is
    inside a CIDR they admit. admitted is None when the namespace has no CIDR-based ingress policy
    (Cilium then decides by identity, which this task does not evaluate)."""
    rows = []
    for ns in backend_ns:
        pols = [p for p in cnps if meta(p)[0] == ns and policy_cidrs(p)]
        allowed = [c for p in pols for c in policy_cidrs(p)]
        per_cidr = []
        for c in snat_cidrs:
            per_cidr.append({"snatCidr": c, "admitted": covered(c, allowed) if pols else None,
                             "admittedBy": [meta(p)[1] for p in pols if covered(c, policy_cidrs(p))]})
        rows.append({
            "namespace": ns,
            "cidrPolicies": [{"name": meta(p)[1], "fromCidrs": policy_cidrs(p),
                              "valid": _cnp_valid(p)} for p in pols],
            "snat": per_cidr,
            "allAdmitted": None if not pols else all(x["admitted"] for x in per_cidr),
        })
    return rows


def _cnp_valid(p):
    for c in ((p.get("status") or {}).get("conditions") or []):
        if c.get("type") == "Valid":
            return c.get("status") == "True"
    return None
