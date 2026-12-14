# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.bgp import GLOBALROUTINGCONFIGS, ROUTINGCONFIGS, ROUTINGTEMPLATES, global_view, routing_config_view, template_view
from f5_bnk.kube import list_items, meta
from f5_bnk.network import INFRAS
from f5_bnk.text import first
from f5_bnk.tmm import TMM_SELECTOR, node_of


def main(ctx, namespace=""):
    globals_, _ = list_items(ctx, GLOBALROUTINGCONFIGS, namespace, required=True)
    rcs, _ = list_items(ctx, ROUTINGCONFIGS, namespace, scope="routingconfigs")
    templates, tstate = list_items(ctx, ROUTINGTEMPLATES, namespace, scope="routingtemplates")
    tmm, pstate = list_items(ctx, "pods", namespace, selector=TMM_SELECTOR, scope="pods")
    infras, istate = list_items(ctx, INFRAS, namespace, scope="infras")
    tmpl_names = {meta(t)[1] for t in templates} if tstate == "ok" else None
    tmm_nodes = {node_of(p) for p in tmm if node_of(p)} if pstate == "ok" else None
    infra_vrfs = {v.get("name") for i in infras for v in (i.get("spec") or {}).get("vrfs") or []} if istate == "ok" else None
    gviews = [global_view(g, tmpl_names if tmpl_names is not None else set(), tmm_nodes) for g in globals_]
    rviews = [routing_config_view(r, tmpl_names if tmpl_names is not None else set(), infra_vrfs) for r in rcs]
    if tmpl_names is None:
        for v in gviews + rviews:
            v["templateExists"] = None
    users = {}
    for v in gviews + rviews:
        if v["template"]:
            users.setdefault(v["template"], []).append(v["name"])
    tviews = [template_view(t, users) for t in templates]
    n = ctx.settings.max_items
    g_shown, g_om = first(sorted(gviews, key=lambda v: (v["namespace"], v["name"])), n)
    r_shown, r_om = first(sorted(rviews, key=lambda v: (v["namespace"], v["name"])), n)
    return {"routing": {
        "globalRoutingConfigs": {"total": len(gviews), "omitted": g_om, "items": g_shown},
        "routingConfigs": {"total": len(rviews), "omitted": r_om, "items": r_shown},
        "routingTemplates": sorted(tviews, key=lambda v: (v["namespace"], v["name"]))[:n],
        "tmmNodes": sorted(tmm_nodes) if tmm_nodes is not None else None,
    }}
