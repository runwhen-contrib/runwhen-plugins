# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.gateway import GATEWAYS, HTTPROUTES
from f5_bnk.kube import list_items, meta
from f5_bnk.network import CNPS, GATEWAYSETTINGS, INFRAS, admission, backend_namespaces, gateway_settings_view, infra_ipams
from f5_bnk.text import first


def _namespace(ctx, namespace):
    rtype = getattr(ctx.resource, "type", "") or ""
    if not namespace and rtype.endswith("/namespace"):
        return ctx.resource.name
    return namespace


def main(ctx, namespace=""):
    ns = _namespace(ctx, namespace)
    settings, _ = list_items(ctx, GATEWAYSETTINGS, ns, required=True)
    infras, _ = list_items(ctx, INFRAS, "", required=True)
    gateways, _ = list_items(ctx, GATEWAYS, ns, scope="gateways")
    routes, rstate = list_items(ctx, HTTPROUTES, "", scope="httproutes")
    cnps, cstate = list_items(ctx, CNPS, "", scope="ciliumnetworkpolicies")
    ipams = infra_ipams(infras)
    rows = []
    for gws in settings:
        view = gateway_settings_view(gws, ipams, gateways)
        snat = view["ingressSnatCidrs"] or [c for p in view["sourceNATPools"] for c in p["cidrs"]]
        for gkey in view["usedByGateways"]:
            gns, gname = gkey.split("/", 1)
            backends = backend_namespaces(routes, gns, gname)
            rows.append({
                "gateway": gkey,
                "gatewaySettings": f"{view['namespace']}/{view['name']}",
                "snatType": view["listener"]["snatType"],
                "snatCidrs": snat,
                "backendNamespaces": backends,
                "namespaces": admission(snat, backends, cnps) if cstate == "ok" else [],
            })
    for r in rows:
        r["notAdmitted"] = [f"{n['namespace']}: {x['snatCidr']}" for n in r["namespaces"] for x in n["snat"]
                            if x["admitted"] is False]
    rows.sort(key=lambda r: r["gateway"])
    shown, omitted = first(rows, ctx.settings.max_items)
    return {"admission": {"total": len(rows), "omitted": omitted, "items": shown,
                          "ciliumPolicies": {"ok": "read", "absent": "not installed", "denied": "forbidden"}[cstate],
                          "routesRead": rstate == "ok",
                          "gatewaysWithBlockedSnat": sorted({r["gateway"] for r in rows if r["notAdmitted"]})}}
