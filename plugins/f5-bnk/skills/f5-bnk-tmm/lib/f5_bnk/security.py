"""Security: SecPolicy / NetPolicy attachments, AFM firewall policies, DDoS, log profiles and HSL.

SecPolicy (gateway.k8s.f5.com/v1alpha1): extensionRefs[] {kind F5BigFwPolicy | F5BigLogProfile |
F5BigDdosGlobal} (max 3, one per kind), targetRefs[] {kind Gateway | GatewayClass | EgressGateway,
name, namespace, sectionName}. F5BigDdosGlobal attaches only through a GatewayClass target. A
cross-namespace target needs the label `secpolicy.gateway.k8s.f5.com/allowed-cross-namespace:
"<policy ns>"` on it. Two policies on the same target and kind: the oldest by creation wins
(GEP-2648). NetPolicy: extensionRefs F5BigCneIrule | F5BigPersistenceProfile | F5BigTcpSetting, one
Gateway target (sectionName = listener). k8s.f5net.com CRs report READY/MESSAGE ("CR config sent to all
grpc endpoints") through conditions Accepted and Programmed.
"""

from f5_bnk.conditions import conditions, not_true, ready_status, status_of
from f5_bnk.kube import labels, meta

SECPOLICIES = "secpolicies.gateway.k8s.f5.com"
NETPOLICIES = "netpolicies.gateway.k8s.f5.com"
EXTENSION_RESOURCES = {
    "F5BigFwPolicy": "f5-big-fw-policies.k8s.f5net.com",
    "F5BigLogProfile": "f5-big-log-profiles.k8s.f5net.com",
    "F5BigDdosGlobal": "f5-big-ddos-globals.k8s.f5net.com",
    "F5BigCneIrule": "f5-big-cne-irules.k8s.f5net.com",
    "F5BigPersistenceProfile": "f5-big-persistence-profiles.k8s.f5net.com",
    "F5BigTcpSetting": "f5-big-tcp-settings.k8s.f5net.com",
}
FWRULELISTS = "f5-big-fw-rulelists.k8s.f5net.com"
ADDRESSLISTS = "f5-big-cne-addresslists.k8s.f5net.com"
PORTLISTS = "f5-big-cne-portlists.k8s.f5net.com"
GLOBALOPTIONS = "f5-big-global-optionses.k8s.f5net.com"
HSLPUBS = "f5-big-log-hslpubs.k8s.f5net.com"
CROSS_NS_LABEL = "secpolicy.gateway.k8s.f5.com/allowed-cross-namespace"


def ready(obj):
    """READY for a k8s.f5net.com CR: its Programmed condition (else Ready), None without status."""
    return ready_status(conditions(obj))


def ready_message(obj):
    for c in conditions(obj):
        if c.get("type") in ("Programmed", "Ready") and c.get("message"):
            return c["message"]
    return None


def _target_key(policy_ns, t):
    kind = t.get("kind")
    if kind == "GatewayClass":
        return f"GatewayClass/{t.get('name')}"
    return f"{kind}/{t.get('namespace') or policy_ns}/{t.get('name')}"


def attachments(policies, kind, extensions, unreadable, targets, listeners):
    """One row per (policy, target): refs resolved, target found, rule checks, then oldest-wins
    conflicts across rows on the same target, section and extension kind.

    extensions: {(kind, namespace, name): object}; unreadable: the kinds that could not be listed
    (their refs are exists None, never False)."""
    rows = []
    for p in policies:
        pns, pname = meta(p)
        spec = p.get("spec") or {}
        created = (p.get("metadata") or {}).get("creationTimestamp")
        exts = []
        for e in spec.get("extensionRefs") or []:
            obj = extensions.get((e.get("kind"), pns, e.get("name")))
            exts.append({"kind": e.get("kind"), "name": e.get("name"),
                         "exists": None if e.get("kind") in unreadable else obj is not None,
                         "ready": ready(obj) if obj else None})
        ancestors = {}
        for a in ((p.get("status") or {}).get("ancestors") or []):
            ref = a.get("ancestorRef") or {}
            ancestors[_target_key(pns, ref)] = status_of(conditions(a, ("conditions",)), "Accepted")
        for t in spec.get("targetRefs") or []:
            tkey = _target_key(pns, t)
            target = targets.get(tkey)
            tns = t.get("namespace") or pns
            problems = []
            if target is None:
                problems.append("target not found")
            if t.get("sectionName") and t.get("kind") == "Gateway":
                if t["sectionName"] not in listeners.get(tkey, ()):
                    problems.append(f"no listener {t['sectionName']!r} on the Gateway")
            if t.get("kind") != "GatewayClass" and any(e["kind"] == "F5BigDdosGlobal" for e in exts):
                problems.append("F5BigDdosGlobal attaches only through a GatewayClass target")
            if target is not None and t.get("kind") != "GatewayClass" and tns != pns:
                if labels(target).get(CROSS_NS_LABEL) != pns:
                    problems.append(f"cross-namespace target without label {CROSS_NS_LABEL}={pns}")
            for e in exts:
                if e["exists"] is False:
                    problems.append(f"{e['kind']} {e['name']} not found in {pns}")
                elif e["ready"] is False:
                    problems.append(f"{e['kind']} {e['name']} not ready")
            rows.append({"kind": kind, "namespace": pns, "name": pname, "createdAt": created,
                         "target": tkey, "section": t.get("sectionName"),
                         "extensions": exts, "targetFound": target is not None,
                         "acceptedByController": ancestors.get(tkey),
                         "problems": problems, "overriddenBy": None})
    # GEP-2648: the oldest policy wins per (target, section, extension kind).
    by_slot = {}
    for r in rows:
        for e in r["extensions"]:
            by_slot.setdefault((r["target"], r["section"], e["kind"]), []).append(r)
    for slot, group in by_slot.items():
        if len(group) < 2:
            continue
        group = sorted(group, key=lambda r: (r["createdAt"] or "", r["namespace"], r["name"]))
        for loser in group[1:]:
            loser["overriddenBy"] = f"{group[0]['namespace']}/{group[0]['name']} ({slot[2]})"
    return rows


def _side(side):
    side = side or {}
    return {k: side.get(k) for k in ("addresses", "addressLists", "ports", "portLists", "vlans", "zones",
                                     "geos", "fqdns", "namespaces") if side.get(k)}


def firewall_view(obj, attached_by, lists):
    """lists: {(tag, name): {namespaces}} for tag address | port | rulelist. A list named by a rule
    is unresolved when no namespace has it; one that exists only in another namespace is reported
    apart (the docs do not say whether BNK resolves list names across namespaces)."""
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    rules, missing, elsewhere = [], [], []

    def check(rule, tag, kind, lname):
        where = lists.get((tag, lname))
        if not where:
            missing.append({"rule": rule, "kind": kind, "name": lname})
        elif ns not in where:
            elsewhere.append({"rule": rule, "kind": kind, "name": lname, "namespaces": sorted(where)})

    for r in spec.get("rule") or []:
        src, dst = _side(r.get("source")), _side(r.get("destination"))
        for side in (src, dst):
            for lname in side.get("addressLists") or []:
                check(r.get("name"), "address", "F5BigCneAddresslist", lname)
            for lname in side.get("portLists") or []:
                check(r.get("name"), "port", "F5BigCnePortlist", lname)
        if r.get("ruleList"):
            check(r.get("name"), "rulelist", "F5BigFwRulelist", r["ruleList"])
        rules.append({"name": r.get("name"), "action": r.get("action"), "protocol": r.get("ipProtocol", "any"),
                      "source": src, "destination": dst, "logging": r.get("logging"),
                      "ruleList": r.get("ruleList"), "description": r.get("description")})
    conds = conditions(obj)
    return {"namespace": ns, "name": name, "description": spec.get("description"), "ready": ready(obj),
            "message": ready_message(obj), "notTrue": not_true(conds), "rules": rules,
            "unresolvedLists": missing, "listsInOtherNamespaces": elsewhere,
            "attachedBy": sorted(attached_by.get((ns, name), []))}


def ddos_view(obj, hsl_names, attached_by):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    vectors = []
    for vname, v in (spec.get("vectors") or {}).items():
        if isinstance(v, dict):
            vectors.append({"vector": vname, "state": v.get("state"),
                            **{k: v.get(k) for k in ("detectionThresholdEps", "detectionThresholdPercentage", "rateLimit",
                                                     "perSrcIpDetectionEps", "perSrcIpLimitEps",
                                                     "perDstIpDetectionEps", "perDstIpLimitEps") if k in v}})
    hsl = spec.get("hslPublisher")
    return {"namespace": ns, "name": name, "ready": ready(obj), "message": ready_message(obj),
            "notTrue": not_true(conditions(obj)),
            "forceSwDos": ((spec.get("dosGlobalOptions") or {}).get("common") or {}).get("forceSwDos"),
            "hardwareOffload": not ((spec.get("dosGlobalOptions") or {}).get("common") or {}).get("forceSwDos", False),
            "vectors": vectors, "hslPublisher": hsl,
            "hslPublisherExists": (hsl in hsl_names.get(ns, set())) if hsl else None,
            "behavioralDos": bool(spec.get("behavioralDos")), "allowListEntries": len(((spec.get("allowList") or {}).get("entries")) or []),
            "attachedBy": sorted(attached_by.get((ns, name), []))}


def log_profile_view(obj, hsl_names, attached_by):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    fw = spec.get("firewall") or {}
    network = fw.get("network") or {}
    pub = spec.get("publisher") or network.get("publisher")
    events = network.get("events") or {}
    return {"namespace": ns, "name": name, "ready": ready(obj), "message": ready_message(obj),
            "notTrue": not_true(conditions(obj)), "publisher": pub,
            "publisherExists": (pub in hsl_names.get(ns, set())) if pub else None,
            "firewallLogging": fw.get("enabled"), "eventsOn": sorted(k for k, v in events.items() if v is True),
            "eventsOff": sorted(k for k, v in events.items() if v is False),
            "format": (network.get("format") or {}).get("type"),
            "attachedBy": sorted(attached_by.get((ns, name), []))}


def hslpub_view(obj):
    ns, name = meta(obj)
    spec = obj.get("spec") or {}
    pools = []
    for p in spec.get("pool") or []:
        endpoints = list(p.get("endpoint") or []) + [f"{m.get('address')}:{m.get('port')}" for m in p.get("members") or []]
        pools.append({"name": p.get("name"), "endpoints": endpoints, "minActiveMembers": p.get("minActiveMembers"),
                      "monitors": sorted((p.get("monitors") or {}).keys())})
    pool_names = {p["name"] for p in pools}
    syslog = [{"name": s.get("name"), "pool": s.get("pool"), "format": s.get("format"), "protocol": s.get("protocol"),
               "poolExists": s.get("pool") in pool_names} for s in spec.get("syslog") or []]
    ipfix = [{"name": s.get("name"), "pool": s.get("pool"), "protocolVersion": s.get("protocolVersion"),
              "poolExists": s.get("pool") in pool_names} for s in spec.get("ipfix") or []]
    return {"namespace": ns, "name": name, "ready": ready(obj), "message": ready_message(obj),
            "notTrue": not_true(conditions(obj)), "pools": pools, "syslog": syslog, "ipfix": ipfix,
            "tokenCountingIds": [f"{ns}-{name}-{s['pool']}-pool" for s in syslog if s.get("pool")]}
