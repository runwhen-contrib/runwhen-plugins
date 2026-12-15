"""Cilium network policies as facts: what each one selects and what each rule admits.

Pure: parsed CiliumNetworkPolicy, CiliumClusterwideNetworkPolicy, CiliumEndpoint and
CiliumCIDRGroup documents in, plain facts out. Semantics follow docs.cilium.io "Layer 3
Examples" / "Layer 4 Examples" / "DNS based" and the CRD reference (cilium.io/v2).
"""

import ipaddress
import re

from k8s_cilium_health.common import condition_of, is_true, nested

CNP = "CiliumNetworkPolicy"
CCNP = "CiliumClusterwideNetworkPolicy"
NAMESPACE_LABEL = "io.kubernetes.pod.namespace"
SOURCES = ("k8s", "any", "reserved", "unspec", "container", "cidr", "fqdn", "kvstore", "cilium-generated")
WORLD_ENTITIES = {"world", "world-ipv4", "world-ipv6", "all"}
RULE_KEYS = (("ingress", False), ("ingressDeny", True), ("egress", False), ("egressDeny", True))
NAMES_LIMIT = 50

# ------------------------------------------------------------- labels ----


def split_key(key):
    """'k8s:app' -> ('k8s', 'app'); 'app' or 'any:app' -> ('any', 'app')."""
    head, sep, rest = str(key).partition(":")
    if sep and head in SOURCES:
        return head, rest
    return "any", str(key)


def endpoint_labels(labels):
    """A CiliumEndpoint's identity labels ['k8s:app=web', 'reserved:host'] -> {(source, key): value}."""
    out = {}
    for item in labels or []:
        text = str(item)
        keypart, _, value = text.partition("=")
        source, key = split_key(keypart)
        out[(source, key)] = value
    return out


def _lookup(labels, key):
    source, name = split_key(key)
    if source != "any":
        return labels.get((source, name))
    for (_src, k), v in labels.items():
        if k == name:
            return v
    return None


def selects(selector, labels):
    """A Cilium endpointSelector against an endpoint's labels. {} selects every endpoint; None
    selects none."""
    if selector is None:
        return False
    for k, v in (selector.get("matchLabels") or {}).items():
        if _lookup(labels, k) != str(v):
            return False
    for expr in selector.get("matchExpressions") or []:
        val = _lookup(labels, expr.get("key"))
        op, values = expr.get("operator"), [str(x) for x in expr.get("values") or []]
        if op == "In" and val not in values:
            return False
        if op == "NotIn" and val in values:
            return False
        if op == "Exists" and val is None:
            return False
        if op == "DoesNotExist" and val is not None:
            return False
    return True


# ------------------------------------------------------------- probes ----


def parse_probe_cidr(text):
    """An IP address or CIDR (the `cidr` input) -> ip_network, None when empty. Raises ValueError."""
    text = (text or "").strip()
    if not text:
        return None
    return ipaddress.ip_network(text, strict=False)


def _net(text):
    try:
        return ipaddress.ip_network(str(text), strict=False)
    except ValueError:
        return None


def _within(probe, cidr):
    net = _net(cidr)
    return net is not None and probe.version == net.version and probe.subnet_of(net)


def fqdn_matches(pattern, name, exact):
    """Cilium toFQDNs: matchName is an exact (case-insensitive) name; in matchPattern `*` alone is
    every name, a leading `**.` is one or more labels, and any other `*` is zero or more DNS
    characters within one label."""
    name = name.lower().rstrip(".")
    pattern = str(pattern).lower().rstrip(".")
    if exact:
        return name == pattern
    if pattern == "*":
        return True
    rx = ""
    rest = pattern
    if rest.startswith("**."):
        rx, rest = r"(?:[-a-z0-9_]+\.)+", rest[3:]
    rx += "".join(r"[-a-z0-9_]*" if ch == "*" else re.escape(ch) for ch in rest)
    return re.fullmatch(rx, name) is not None


# -------------------------------------------------------------- rules ----


def _ports(rule):
    ports, l7 = [], False
    for tp in rule.get("toPorts") or []:
        l7 = l7 or bool(tp.get("rules"))
        for p in tp.get("ports") or []:
            text = f"{p.get('port', '0')}"
            if p.get("endPort"):
                text += f"-{p['endPort']}"
            ports.append(f"{text}/{p.get('protocol') or 'ANY'}")
    return ports, l7


def rule_view(rule, direction, deny, index, cidr_groups, probe=None, fqdn=None):
    """One ingress/egress (or deny) rule: its peers (CIDRs with CIDR groups resolved, endpoint
    selectors, entities, FQDNs), ports, and whether it covers the probe CIDR and FQDN."""
    prefix = "from" if direction == "ingress" else "to"
    cidrs = [str(c) for c in rule.get(f"{prefix}CIDR") or []]
    excepts, group_refs, unresolved = [], [], []
    for entry in rule.get(f"{prefix}CIDRSet") or []:
        if entry.get("cidr"):
            cidrs.append(str(entry["cidr"]))
        ref = entry.get("cidrGroupRef")
        if ref:
            group_refs.append(ref)
            if ref in cidr_groups:
                cidrs.extend(cidr_groups[ref])
            else:
                unresolved.append(ref)
        excepts.extend(str(x) for x in entry.get("except") or [])
    entities = [str(e) for e in rule.get(f"{prefix}Entities") or []]
    endpoints = rule.get(f"{prefix}Endpoints")
    fqdns = []
    if direction == "egress":
        for f in rule.get("toFQDNs") or []:
            if f.get("matchName"):
                fqdns.append({"matchName": f["matchName"]})
            elif f.get("matchPattern"):
                fqdns.append({"matchPattern": f["matchPattern"]})
    ports, l7 = _ports(rule)
    peer_keys = [k for k in rule if k.startswith(prefix) and k != "toPorts"]
    if direction == "egress" and rule.get("toFQDNs"):
        peer_keys.append("toFQDNs")
    l3_wildcard = not peer_keys
    covers = None
    if probe is not None:
        covers = (
            l3_wildcard
            or bool(set(entities) & WORLD_ENTITIES)
            or any(_within(probe, c) for c in cidrs)
        ) and not any(_within(probe, e) for e in excepts)
    matches = None
    if fqdn and direction == "egress":
        matches = any(
            fqdn_matches(f.get("matchName") or f.get("matchPattern"), fqdn, "matchName" in f)
            for f in fqdns
        ) or (l3_wildcard or "all" in entities)
    return {
        "index": index,
        "direction": direction,
        "deny": deny,
        "cidrs": nested(cidrs),
        "cidrExcepts": nested(excepts),
        "cidrGroupRefs": nested(group_refs),
        "unresolvedCidrGroups": nested(unresolved),
        "entities": nested(entities),
        "endpointSelectors": None if endpoints is None else nested(endpoints),
        "fqdns": nested(fqdns),
        "ports": nested(ports),
        "l7Rules": l7,
        "allPeers": l3_wildcard,
        "coversCidr": covers,
        "matchesFqdn": matches,
    }


def _verdict(rules, direction, flag):
    """Whether the probe passes `direction`: some allow rule covers it and no deny rule does.
    None when there was no probe or the policy has no rule in that direction."""
    allow = [r for r in rules if r["direction"] == direction and not r["deny"]]
    deny = [r for r in rules if r["direction"] == direction and r["deny"]]
    if not allow and not deny:
        return None
    if any(r[flag] is None for r in allow + deny):
        return None
    return any(r[flag] for r in allow) and not any(r[flag] for r in deny)


# ------------------------------------------------------------ policies ----


def policy_key(obj):
    meta = obj.get("metadata") or {}
    return (obj.get("kind") or "", meta.get("namespace") or "", meta.get("name") or "")


def policy_specs(obj):
    """A policy's rules: `spec` and every entry of `specs` (a policy may carry several)."""
    out = []
    if obj.get("spec"):
        out.append(obj["spec"])
    out.extend(obj.get("specs") or [])
    return out


def endpoint_view(cep):
    status = cep.get("status") or {}
    identity = status.get("identity") or {}
    policy = status.get("policy") or {}
    addressing = ((status.get("networking") or {}).get("addressing")) or []
    meta = cep.get("metadata") or {}
    return {
        "name": meta.get("name"),
        "namespace": meta.get("namespace"),
        "identity": identity.get("id"),
        "state": status.get("state"),
        "ingressEnforcing": (policy.get("ingress") or {}).get("enforcing"),
        "egressEnforcing": (policy.get("egress") or {}).get("enforcing"),
        "ipv4": next((a.get("ipv4") for a in addressing if a.get("ipv4")), None),
        "selectedBy": [],
    }


def policy_selects(obj, spec, cep):
    """Whether this spec of the policy selects the CiliumEndpoint (a CNP only in its namespace)."""
    meta = obj.get("metadata") or {}
    if obj.get("kind") == CNP and (cep.get("metadata") or {}).get("namespace") != meta.get("namespace"):
        return False
    if "nodeSelector" in spec and "endpointSelector" not in spec:
        return False  # a host policy selects nodes, not endpoints
    labels = endpoint_labels(((cep.get("status") or {}).get("identity") or {}).get("labels"))
    return selects(spec.get("endpointSelector"), labels)


def policy_view(obj, ceps, cidr_groups, probe=None, fqdn=None):
    """A policy as facts: Valid condition, what it selects, and its rules."""
    meta = obj.get("metadata") or {}
    specs = policy_specs(obj)
    rules, selected, node_selector = [], [], False
    for spec in specs:
        node_selector = node_selector or ("nodeSelector" in spec and "endpointSelector" not in spec)
        for key, deny in RULE_KEYS:
            direction = "ingress" if key.startswith("ingress") else "egress"
            for rule in spec.get(key) or []:
                rules.append(
                    rule_view(rule, direction, deny, len(rules), cidr_groups, probe, fqdn)
                )
    for cep in ceps:
        if any(policy_selects(obj, spec, cep) for spec in specs):
            selected.append(cep)
    valid = condition_of(obj, "Valid")
    description = next((s.get("description") for s in specs if s.get("description")), None)
    view = {
        "kind": obj.get("kind"),
        "name": meta.get("name"),
        "namespace": meta.get("namespace"),
        "description": description,
        "valid": is_true(valid),
        "validCondition": valid,
        "endpointSelectors": nested(s.get("endpointSelector") for s in specs if "endpointSelector" in s),
        "selectsNodes": node_selector,
        "selectedEndpointCount": len(selected),
        "selectedEndpoints": nested(
            sorted(f"{(c.get('metadata') or {}).get('namespace')}/{(c.get('metadata') or {}).get('name')}" for c in selected),
            NAMES_LIMIT,
        ),
        "ingressRuleCount": sum(1 for r in rules if r["direction"] == "ingress"),
        "egressRuleCount": sum(1 for r in rules if r["direction"] == "egress"),
        "rules": nested(rules),
        "admitsCidrIngress": _verdict(rules, "ingress", "coversCidr") if probe is not None else None,
        "admitsCidrEgress": _verdict(rules, "egress", "coversCidr") if probe is not None else None,
        "allowsFqdnEgress": _verdict(rules, "egress", "matchesFqdn") if fqdn else None,
        "annotations": annotations(meta),
    }
    return view, selected


def annotations(meta):
    """The object's annotations (a change number, an owner), kubectl's own left out; values cut at
    256 characters, at most 20."""
    out = {}
    for k, v in sorted((meta.get("annotations") or {}).items()):
        if k.startswith("kubectl.kubernetes.io/") or len(out) >= 20:
            continue
        out[k] = str(v)[:256]
    return out or None


def cidr_group_map(groups):
    """{CiliumCIDRGroup name: [its externalCIDRs]}."""
    return {
        (g.get("metadata") or {}).get("name"): [str(c) for c in (g.get("spec") or {}).get("externalCIDRs") or []]
        for g in groups or []
    }


def policies_output(policies, ceps, cidr_groups, probe, fqdn, max_items):
    """(policy views, endpoint views, counts). Policies: invalid first, then CNPs by namespace,
    then CCNPs. Endpoints: enforcing ones with no selecting policy cannot happen; they are
    ordered by namespace and name and carry the policies that select them."""
    eps = {((c.get("metadata") or {}).get("namespace"), (c.get("metadata") or {}).get("name")): endpoint_view(c) for c in ceps}
    views = []
    for obj in sorted(policies, key=policy_key):
        view, selected = policy_view(obj, ceps, cidr_groups, probe, fqdn)
        views.append(view)
        label = f"{view['kind']}/{view['namespace'] + '/' if view['namespace'] else ''}{view['name']}"
        for cep in selected:
            meta = cep.get("metadata") or {}
            eps[(meta.get("namespace"), meta.get("name"))]["selectedBy"].append(label)
    views.sort(key=lambda v: (v["valid"] is not False, v["kind"] != CNP, v["namespace"] or "", v["name"] or ""))
    endpoints = sorted(eps.values(), key=lambda e: (e["namespace"] or "", e["name"] or ""))
    for e in endpoints:
        e["selectedBy"] = nested(e["selectedBy"])
    counts = {
        "policies": len(views),
        "invalid": sum(1 for v in views if v["valid"] is False),
        "endpoints": len(endpoints),
        "ingressEnforced": sum(1 for e in endpoints if e["ingressEnforcing"]),
        "egressEnforced": sum(1 for e in endpoints if e["egressEnforcing"]),
        "notReady": sum(1 for e in endpoints if e["state"] not in ("ready", None)),
        "unselected": sum(1 for e in endpoints if not e["selectedBy"]),
    }
    return views[: int(max_items)], endpoints[: int(max_items)], counts
