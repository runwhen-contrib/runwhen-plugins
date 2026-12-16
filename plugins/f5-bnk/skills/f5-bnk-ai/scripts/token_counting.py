# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.ai import hsl_pool_ids, other_ai_annotations, token_counting_view
from f5_bnk.gateway import GATEWAYS
from f5_bnk.kube import list_items
from f5_bnk.security import HSLPUBS
from f5_bnk.text import first


def main(ctx, namespace=""):
    rtype = getattr(ctx.resource, "type", "") or ""
    target = None
    if rtype.endswith("/gateway"):
        target = (ctx.resource.namespace, ctx.resource.name)
        namespace = ctx.resource.namespace
    gateways, _ = list_items(ctx, GATEWAYS, namespace, required=True)
    if target:
        gateways = [g for g in gateways if ((g.get("metadata") or {}).get("namespace"), (g.get("metadata") or {}).get("name")) == target]
    hsl, hstate = list_items(ctx, HSLPUBS, "", scope="f5-big-log-hslpubs")
    ids = hsl_pool_ids(hsl) if hstate == "ok" else None
    views = []
    for g in gateways:
        v = token_counting_view(g, ids)
        v["otherAiAnnotations"] = other_ai_annotations(g)
        views.append(v)
    views.sort(key=lambda v: v["gateway"])
    shown, omitted = first(views, ctx.settings.max_items)
    return {"tokenCounting": {"total": len(views), "omitted": omitted, "items": shown,
                              "enabledOn": [v["gateway"] for v in views if v.get("enabled")],
                              "enforcingOn": [v["gateway"] for v in views if v.get("enforcement")],
                              "hslPublisherIds": sorted(ids) if ids is not None else None}}
