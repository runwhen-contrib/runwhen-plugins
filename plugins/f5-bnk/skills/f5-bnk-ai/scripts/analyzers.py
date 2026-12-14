# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.ai import ANALYZERS, analyzer_view
from f5_bnk.gateway import HTTPROUTES
from f5_bnk.install import CNEINSTANCES
from f5_bnk.kube import deployment_counts, key, list_items, meta
from f5_bnk.text import first


def main(ctx, namespace=""):
    analyzers, astate = list_items(ctx, ANALYZERS, namespace, scope="f5-big-analyzers")
    routes, _ = list_items(ctx, HTTPROUTES, "", scope="httproutes")
    cnes, cstate = list_items(ctx, CNEINSTANCES, "", scope="cneinstances")
    views = sorted((analyzer_view(a, {key(r): r for r in routes}) for a in analyzers), key=lambda v: (v["namespace"], v["name"]))
    intelligent = None
    analyzer_pods = []
    if cstate == "ok":
        intelligent = {f"{meta(c)[0]}/{meta(c)[1]}": bool(((c.get("spec") or {}).get("intelligentLB") or {}).get("enabled")) for c in cnes}
        for ns in sorted({meta(c)[0] for c in cnes}):
            deps, _ = list_items(ctx, "deployments.apps", ns, scope=f"deployments/{ns}")
            analyzer_pods.extend(deployment_counts(d) for d in deps if meta(d)[1].startswith("f5-analyzer"))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"analyzers": {"total": len(views), "omitted": omitted, "items": shown,
                          "served": astate != "absent", "intelligentLbEnabled": intelligent,
                          "analyzerDeployments": analyzer_pods}}
