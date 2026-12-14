"""BGP routing CRs (OcNOS in the f5-tmm-routing container) and their live sessions.

GlobalRoutingConfig / RoutingConfig / RoutingTemplate are k8s.f5net.com/v1alpha1 and immutable
(delete and recreate; how-tos__border-gateway-protocol__bnk-crd-reference-bgp-routing). A
GlobalRoutingConfig's peers are `bgp.neighbors[]` (every TMM) and `bgp.peerGroups[].nodePeers[]`
(per DPU node); a RoutingConfig adds per-VRF neighbors. Status: Accepted and Programmed ("delivered
to the TMM routing containers"); delivery says nothing about whether the sessions come up.
"""

from f5_bnk.conditions import conditions, not_true, status_of
from f5_bnk.kube import meta
from f5_bnk.nets import covered

GLOBALROUTINGCONFIGS = "globalroutingconfigs.k8s.f5net.com"
ROUTINGCONFIGS = "routingconfigs.k8s.f5net.com"
ROUTINGTEMPLATES = "routingtemplates.k8s.f5net.com"
FORBIDDEN_TEMPLATE_STRINGS = ("os.Exit", "syscall.", "exec.Command", "os.Remove", "os.RemoveAll",
                              "ioutil.WriteFile", "os.WriteFile")


def _neighbor(n):
    return {"address": n.get("ip") or n.get("interface"), "interface": bool(n.get("interface")),
            "remoteAs": n.get("remoteAs"), "families": n.get("families") or []}


def global_view(obj, templates, tmm_nodes):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    bgp = spec.get("bgp") or {}
    conds = conditions(obj)
    router_subnet = None
    if bgp.get("routerIdSubnet") and bgp.get("routerIdPrefix") is not None:
        router_subnet = f"{bgp['routerIdSubnet']}/{bgp['routerIdPrefix']}"
    groups, peered_nodes = [], set()
    for g in bgp.get("peerGroups") or []:
        node_peers = []
        for np_ in g.get("nodePeers") or []:
            node = np_.get("nodeName")
            peered_nodes.add(node)
            node_peers.append({"node": node, "addresses": np_.get("addresses") or [],
                               "nodeRunsTmm": (node in tmm_nodes) if tmm_nodes is not None else None})
        groups.append({"name": g.get("name"), "remoteAs": g.get("asn"), "ebgpMultihop": g.get("ebgpMultihop"),
                       "softReconfiguration": g.get("softReconf"), "acceptsIPv4": g.get("acceptsIPv4"),
                       "acceptsIPv6": g.get("acceptsIPv6"), "nodePeers": node_peers})
    template = (spec.get("templateRef") or {}).get("name")
    return {
        "namespace": ns,
        "name": name,
        "createdAt": (obj.get("metadata") or {}).get("creationTimestamp"),
        "accepted": status_of(conds, "Accepted"),
        "programmed": status_of(conds, "Programmed"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "template": template,
        "templateExists": template in templates if template else None,
        "startAsn": bgp.get("startASN"),
        "endAsn": bgp.get("endASN"),
        "routerIdSubnet": router_subnet,
        "routerIdSource": bgp.get("routerIdSource"),
        "bfd": bgp.get("bfd"),
        "virtualIpSubnet": (f"{spec['virtualIpSubnet']}/{spec.get('virtualIpPrefixlen')}"
                            if spec.get("virtualIpSubnet") else None),
        "neighbors": [_neighbor(n) for n in bgp.get("neighbors") or []],
        "peerGroups": groups,
        "tmmNodesWithoutNodePeers": sorted(n for n in (tmm_nodes or []) if n not in peered_nodes) if groups else [],
        "nodePeersOnNodesWithoutTmm": sorted(n for n in peered_nodes if tmm_nodes is not None and n not in tmm_nodes),
        "neighborSecretRefs": [{"address": s.get("address"), "secret": (s.get("secretRef") or {}).get("name")}
                               for s in spec.get("neighborSecrets") or []],
        "addressesOutsideRouterIdSubnet": sorted({a for g in groups for p in g["nodePeers"] for a in p["addresses"]
                                                  if router_subnet and covered(a, [router_subnet]) is False}),
    }


def routing_config_view(obj, templates, infra_vrfs):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    conds = conditions(obj)
    template = (spec.get("templateRef") or {}).get("name")
    vrf = spec.get("vrf")
    return {
        "namespace": ns,
        "name": name,
        "createdAt": (obj.get("metadata") or {}).get("creationTimestamp"),
        "accepted": status_of(conds, "Accepted"),
        "programmed": status_of(conds, "Programmed"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "template": template,
        "templateExists": template in templates if template else None,
        "vrf": vrf,
        "vrfInInfra": (vrf in infra_vrfs) if (vrf and infra_vrfs is not None) else None,
        "vxlan": (spec.get("vxlanRef") or {}).get("name") if isinstance(spec.get("vxlanRef"), dict) else spec.get("vxlanRef"),
        "neighbors": [_neighbor(n) for n in spec.get("neighbors") or []],
        "irbInterfaces": [{"id": i.get("id"), "ipv4": f"{i.get('ipv4Address')}/{i.get('ipv4Prefix')}" if i.get("ipv4Address") else None}
                          for i in spec.get("irbInterfaces") or []],
    }


def template_view(obj, users):
    ns, name = meta(obj)
    body = (obj.get("spec") or {}).get("body") or ""
    conds = conditions(obj)
    return {"namespace": ns, "name": name, "programmed": status_of(conds, "Programmed"),
            "notTrue": not_true(conds), "lines": len(body.splitlines()),
            "forbiddenStrings": [s for s in FORBIDDEN_TEMPLATE_STRINGS if s in body],
            "usedBy": sorted(users.get(name, []))}


def expected_peers(node, globals_, routing_configs):
    """Addresses a node's TMM should peer with: global neighbors, its nodePeers, RoutingConfig neighbors."""
    out = []
    for g in globals_:
        for n in g["neighbors"]:
            out.append({"address": n["address"], "source": f"globalroutingconfig/{g['name']}", "remoteAs": n["remoteAs"]})
        for pg in g["peerGroups"]:
            for p in pg["nodePeers"]:
                if p["node"] == node:
                    out.extend({"address": a, "source": f"globalroutingconfig/{g['name']} peerGroup {pg['name']}",
                                "remoteAs": pg["remoteAs"]} for a in p["addresses"])
    for rc in routing_configs:
        for n in rc["neighbors"]:
            out.append({"address": n["address"], "source": f"routingconfig/{rc['name']} vrf {rc.get('vrf')}",
                        "remoteAs": n["remoteAs"], "vrf": rc.get("vrf")})
    return out


def compare_sessions(summary, expected):
    """Join a parsed `show bgp summary` with the peers the CRs ask for (default VRF only: RoutingConfig
    neighbors live in their VRF's table and are listed, not judged)."""
    seen = {n["address"]: n for n in summary.get("neighbors") or []}
    rows = []
    for e in expected:
        n = seen.get(e["address"])
        rows.append({
            "address": e["address"],
            "source": e["source"],
            "vrf": e.get("vrf"),
            "inSummary": n is not None,
            "state": n["state"] if n else None,
            "established": n["established"] if n else (None if e.get("vrf") else False),
            "upDown": n["upDown"] if n else None,
            "prefixesReceived": n["prefixesReceived"] if n else None,
        })
    configured = {e["address"] for e in expected}
    unexpected = [n for a, n in seen.items() if a not in configured]
    return rows, unexpected
