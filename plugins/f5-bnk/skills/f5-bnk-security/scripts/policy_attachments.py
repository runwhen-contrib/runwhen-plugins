# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.gateway import GATEWAYCLASSES, GATEWAYS
from f5_bnk.kube import list_items, meta
from f5_bnk.network import EGRESSGATEWAYS
from f5_bnk.security import EXTENSION_RESOURCES, NETPOLICIES, SECPOLICIES, attachments
from f5_bnk.text import first


def main(ctx, namespace=""):
    secp, _ = list_items(ctx, SECPOLICIES, namespace, required=True)
    netp, nstate = list_items(ctx, NETPOLICIES, namespace, scope="netpolicies")
    extensions, unreadable = {}, set()
    for kind, resource in EXTENSION_RESOURCES.items():
        items, state = list_items(ctx, resource, "", scope=resource)
        if state != "ok":
            unreadable.add(kind)
        for o in items:
            extensions[(kind, *meta(o))] = o
    targets, listeners = {}, {}
    for kind, resource in (("Gateway", GATEWAYS), ("GatewayClass", GATEWAYCLASSES), ("EgressGateway", EGRESSGATEWAYS)):
        items, _ = list_items(ctx, resource, "", scope=resource)
        for o in items:
            ns, name = meta(o)
            k = f"{kind}/{name}" if kind == "GatewayClass" else f"{kind}/{ns}/{name}"
            targets[k] = o
            listeners[k] = {l.get("name") for l in (o.get("spec") or {}).get("listeners") or []}
    rows = attachments(secp, "SecPolicy", extensions, unreadable, targets, listeners) + \
        attachments(netp, "NetPolicy", extensions, unreadable, targets, listeners)
    rows.sort(key=lambda r: (r["kind"], r["namespace"], r["name"], r["target"]))
    effective = {}
    for r in rows:
        if r["overriddenBy"]:
            continue
        for e in r["extensions"]:
            effective.setdefault(r["target"] + (f"#{r['section']}" if r["section"] else ""), []).append(
                f"{e['kind']} {r['namespace']}/{e['name']}")
    shown, omitted = first(rows, ctx.settings.max_items)
    return {"attachments": {"total": len(rows), "omitted": omitted, "items": shown,
                            "withProblems": [f"{r['kind']} {r['namespace']}/{r['name']} -> {r['target']}" for r in rows if r["problems"]],
                            "overridden": [f"{r['kind']} {r['namespace']}/{r['name']}" for r in rows if r["overriddenBy"]],
                            "effectiveByTarget": {k: sorted(v) for k, v in sorted(effective.items())},
                            "unreadableExtensionKinds": sorted(unreadable), "netPoliciesRead": nstate == "ok"}}
