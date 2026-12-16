"""Gateway API as BNK implements it: GatewayClass (controllerName f5.com/<ns>-f5-cne-controller),
Gateway (spec.infrastructure.parametersRef -> GatewaySettings, F5 infrastructure annotations), and the
routes attached to it with their backends and ReferenceGrants.

Failure reasons BNK documents (ref/bnk-gateway/gateway-api__gateway): Gateway Accepted False
ListenersNotValid | UnsupportedAddress; Programmed False Invalid | AddressNotAssigned |
AddressNotUsable; Listener Accepted False UnsupportedProtocol | InvalidCertificateRef; Listener
ResolvedRefs False RefNotPermitted | InvalidRouteKinds | InvalidCertificateRef; HTTPRoute Accepted
False NoMatchingParent | NotAllowedByListeners | NoMatchingListenerHostname | UnsupportedValue,
PartiallyInvalid True UnsupportedValue.
"""

import re

from f5_bnk.conditions import conditions, not_true, status_of
from f5_bnk.kube import annotations, meta, labels

GATEWAYCLASSES = "gatewayclasses.gateway.networking.k8s.io"
GATEWAYS = "gateways.gateway.networking.k8s.io"
HTTPROUTES = "httproutes.gateway.networking.k8s.io"
GRPCROUTES = "grpcroutes.gateway.networking.k8s.io"
REFERENCEGRANTS = "referencegrants.gateway.networking.k8s.io"
L4ROUTES = "l4routes.gateway.k8s.f5.com"
ROUTE_KINDS = (("HTTPRoute", HTTPROUTES), ("GRPCRoute", GRPCROUTES), ("L4Route", L4ROUTES))
F5_INFRA_ANNOTATIONS = ("k8s.f5.com/ai-token-counting", "k8s.f5.com/ai", "k8s.f5.com/ai-llm-router",
                        "k8s.f5.com/snat-type", "k8s.f5.com/external-bigip-config")
_CONTROLLER = re.compile(r"^f5\.com/(?P<ns>.+)-f5-(?:cne|gateway)-controller$")
GROUP_OF_KIND = {"Service": "", "InferencePool": "inference.networking.k8s.io"}


def is_f5_class(gc):
    return str(((gc.get("spec") or {}).get("controllerName") or "")).startswith("f5.com/")


def gateway_class_view(gc, gateways, cne_namespaces):
    _, name = meta(gc)
    controller = (gc.get("spec") or {}).get("controllerName")
    m = _CONTROLLER.match(controller or "")
    conds = conditions(gc)
    features = [f.get("name") for f in ((gc.get("status") or {}).get("supportedFeatures") or []) if isinstance(f, dict)]
    used = sorted(f"{meta(g)[0]}/{meta(g)[1]}" for g in gateways if (g.get("spec") or {}).get("gatewayClassName") == name)
    return {
        "name": name,
        "controllerName": controller,
        "controllerNamespace": m.group("ns") if m else None,
        "controllerNamespaceHasCneInstance": (m.group("ns") in cne_namespaces) if (m and cne_namespaces is not None) else None,
        "accepted": status_of(conds, "Accepted"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "supportedFeatures": len(features),
        "gateways": used,
    }


def _listener_spec(spec_listeners, name):
    return next((l for l in spec_listeners if l.get("name") == name), {})


def gateway_view(gw, settings_by_key, ipam_views, gateway_classes):
    ns, name = meta(gw)
    spec = gw.get("spec") or {}
    status = gw.get("status") or {}
    conds = conditions(gw)
    infra = spec.get("infrastructure") or {}
    pref = infra.get("parametersRef") or {}
    settings = None
    if pref.get("kind") == "GatewaySettings" and pref.get("name"):
        gws = settings_by_key.get(f"{ns}/{pref['name']}")
        settings = {"name": pref["name"], "exists": gws is not None,
                    "accepted": status_of(conditions(gws), "Accepted") if gws else None,
                    "resolvedRefs": status_of(conditions(gws), "ResolvedRefs") if gws else None}
    listeners = []
    by_name = {l.get("name"): l for l in status.get("listeners") or []}
    for l in spec.get("listeners") or []:
        st = by_name.get(l.get("name")) or {}
        lconds = conditions(st, ("conditions",))
        tls = l.get("tls") or {}
        listeners.append({
            "name": l.get("name"),
            "protocol": l.get("protocol"),
            "port": l.get("port"),
            "hostname": l.get("hostname"),
            "allowedNamespaces": ((l.get("allowedRoutes") or {}).get("namespaces") or {}).get("from", "Same"),
            "allowedKinds": [k.get("kind") for k in (l.get("allowedRoutes") or {}).get("kinds") or []],
            "tlsMode": tls.get("mode"),
            "certificateRefs": [c.get("name") for c in tls.get("certificateRefs") or []],
            "tlsOptions": tls.get("options") or {},
            "attachedRoutes": st.get("attachedRoutes"),
            "accepted": status_of(lconds, "Accepted"),
            "programmed": status_of(lconds, "Programmed"),
            "resolvedRefs": status_of(lconds, "ResolvedRefs"),
            "notTrue": not_true(lconds),
            "inStatus": bool(st),
        })
    ann = infra.get("annotations") or {}
    gc = gateway_classes.get(spec.get("gatewayClassName"))
    ipam = [v for v in ipam_views if v.get("gateway") == f"{ns}/{name}"]
    spec_addrs = [a.get("value") for a in spec.get("addresses") or []]
    status_addrs = [a.get("value") for a in status.get("addresses") or []]
    return {
        "namespace": ns,
        "name": name,
        "gatewayClass": spec.get("gatewayClassName"),
        "gatewayClassAccepted": status_of(conditions(gc), "Accepted") if gc else None,
        "gatewayClassIsF5": is_f5_class(gc) if gc else None,
        "accepted": status_of(conds, "Accepted"),
        "programmed": status_of(conds, "Programmed"),
        "conditions": conds,
        "notTrue": not_true(conds),
        "requestedAddresses": spec_addrs,
        "addresses": status_addrs,
        "requestedAddressesAssigned": all(a in status_addrs for a in spec_addrs) if spec_addrs else None,
        "gatewaySettings": settings,
        "f5Annotations": sorted(k for k in ann if k in F5_INFRA_ANNOTATIONS),
        "listeners": listeners,
        "listenersNotReady": [l["name"] for l in listeners if l["notTrue"] or not l["inStatus"]],
        "attachedRoutes": sum(l["attachedRoutes"] or 0 for l in listeners),
        "ipamAllocations": [{"ipam": v["name"], "allocations": v["allocations"], "notOk": v["notOk"], "missing": v["missing"]} for v in ipam],
    }


def attached(route, gw_ns, gw_name):
    """The parentRefs of a route that point at the Gateway (a route's parentRef namespace defaults
    to its own)."""
    rns, _ = meta(route)
    return [p for p in (route.get("spec") or {}).get("parentRefs") or []
            if p.get("name") == gw_name and (p.get("namespace") or rns) == gw_ns
            and (p.get("kind") or "Gateway") == "Gateway"]


def grant_permits(grants, route_kind, route_ns, target_ns, target_kind, target_name):
    """Whether a ReferenceGrant in target_ns lets `route_kind` routes in route_ns refer to the target."""
    group = GROUP_OF_KIND.get(target_kind, None)
    for g in grants:
        if meta(g)[0] != target_ns:
            continue
        spec = g.get("spec") or {}
        froms = any(f.get("kind") == route_kind and f.get("namespace") == route_ns
                    and f.get("group", "gateway.networking.k8s.io") in ("gateway.networking.k8s.io", "gateway.k8s.f5.com")
                    for f in spec.get("from") or [])
        tos = any(t.get("kind") == target_kind and (group is None or (t.get("group") or "") == group)
                  and (not t.get("name") or t.get("name") == target_name) for t in spec.get("to") or [])
        if froms and tos:
            return f"{target_ns}/{meta(g)[1]}"
    return None


def route_view(kind, route, gw_ns, gw_name, services, pools, grants):
    rns, rname = meta(route)
    spec = route.get("spec") or {}
    my_parents = []
    for p in (route.get("status") or {}).get("parents") or []:
        ref = p.get("parentRef") or {}
        if ref.get("name") == gw_name and (ref.get("namespace") or rns) == gw_ns:
            pconds = conditions(p, ("conditions",))
            my_parents.append({"sectionName": ref.get("sectionName"), "accepted": status_of(pconds, "Accepted"),
                               "resolvedRefs": status_of(pconds, "ResolvedRefs"),
                               "partiallyInvalid": status_of(pconds, "PartiallyInvalid"),
                               "notTrue": not_true(pconds, negative=("PartiallyInvalid",))})
    backends = []
    for i, rule in enumerate(spec.get("rules") or []):
        for b in rule.get("backendRefs") or []:
            bkind = b.get("kind") or "Service"
            bns = b.get("namespace") or rns
            bname = b.get("name")
            exists, port_ok = None, None
            if bkind == "Service":
                svc = services.get(f"{bns}/{bname}")
                exists = svc is not None if services is not None else None
                if svc is not None and b.get("port") is not None:
                    port_ok = any(p.get("port") == b.get("port") for p in (svc.get("spec") or {}).get("ports") or [])
            elif bkind == "InferencePool":
                exists = (f"{bns}/{bname}" in pools) if pools is not None else None
            cross = bns != rns
            backends.append({
                "rule": i,
                "kind": bkind,
                "namespace": bns,
                "name": bname,
                "port": b.get("port"),
                "weight": b.get("weight"),
                "exists": exists,
                "portExists": port_ok,
                "crossNamespace": cross,
                "referenceGrant": grant_permits(grants, kind, rns, bns, bkind, bname) if cross else None,
            })
    ann = annotations(route)
    return {
        "kind": kind,
        "namespace": rns,
        "name": rname,
        "hostnames": spec.get("hostnames") or [],
        "sections": [p.get("sectionName") for p in attached(route, gw_ns, gw_name)],
        "parentStatus": my_parents,
        "hasParentStatus": bool(my_parents),
        "rules": len(spec.get("rules") or []),
        "backends": backends,
        "backendsMissing": [f"{b['kind']} {b['namespace']}/{b['name']}" for b in backends if b["exists"] is False],
        "crossNamespaceWithoutGrant": [f"{b['kind']} {b['namespace']}/{b['name']}" for b in backends
                                       if b["crossNamespace"] and not b["referenceGrant"]],
        "sseEnabled": ann.get("k8s.f5.com/sse-enabled") == "true",
        "analyzerWeights": "k8s.f5.com/service-settings" in ann,
        "labels": {k: v for k, v in labels(route).items() if k.startswith("tenant") or "nordlys" in k or "f5" in k},
    }
