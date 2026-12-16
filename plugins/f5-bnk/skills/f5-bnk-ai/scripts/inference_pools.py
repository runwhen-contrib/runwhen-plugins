# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.ai import F5EPPS, INFERENCEPOOLS, epp_view, pool_view
from f5_bnk.gateway import HTTPROUTES
from f5_bnk.install import CNEINSTANCES
from f5_bnk.kube import get_item, list_items, meta, selector_arg
from f5_bnk.text import first


def main(ctx, namespace=""):
    pools, _ = list_items(ctx, INFERENCEPOOLS, namespace, required=True)
    epps, estate = list_items(ctx, F5EPPS, namespace, scope="f5-epps")
    cnes, cstate = list_items(ctx, CNEINSTANCES, "", scope="cneinstances")
    routes, _ = list_items(ctx, HTTPROUTES, "", scope="httproutes")
    pods, services = [], []
    for pool in sorted(pools, key=meta):
        pns, _ = meta(pool)
        spec = pool.get("spec") or {}
        sel = selector_arg(spec.get("selector") or {})
        if sel:
            got, _ = list_items(ctx, "pods", pns, selector=sel, scope=f"pods/{pns}")
            pods.extend(got)
        picker = (spec.get("endpointPickerRef") or {}).get("name")
        if picker:
            svc, _ = get_item(ctx, "services", picker, pns, scope=f"services/{pns}")
            if svc:
                services.append(svc)
    epp_ns = None
    if cstate == "ok":
        epp_ns = sorted({n for c in cnes for n in ((c.get("spec") or {}).get("eppNamespaces") or [])})
    epp_views = [epp_view(e, epp_ns) for e in epps]
    views = sorted((pool_view(p, epp_views, pods, services, routes) for p in pools), key=lambda v: (v["namespace"], v["name"]))
    pooled = {(v["namespace"], v["name"]) for v in views}
    orphans = [e for e in epp_views if (e["namespace"], e["pool"]) not in pooled]
    shown, omitted = first(views, ctx.settings.max_items)
    return {"inferencePools": {"total": len(views), "omitted": omitted, "items": shown,
                               "eppsWithoutPool": orphans, "f5eppServed": estate != "absent",
                               "cneEppNamespaces": epp_ns}}
