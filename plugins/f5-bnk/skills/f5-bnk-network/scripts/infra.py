# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.kube import list_items, meta
from f5_bnk.network import INFRAS, IPAMRANGES, NADS, infra_view
from f5_bnk.text import first


def main(ctx, namespace=""):
    infras, _ = list_items(ctx, INFRAS, namespace, required=True)
    ranges, rstate = list_items(ctx, IPAMRANGES, namespace, scope="ipamranges")
    nads, nstate = list_items(ctx, NADS, "", scope="network-attachment-definitions")
    nads_by_ns = {}
    if nstate == "ok":
        for d in nads:
            nads_by_ns.setdefault(meta(d)[0], set()).add(meta(d)[1])
        # A NAD named without a namespace in the Infra may live in any namespace Multus searches;
        # report missing only when no namespace has it.
        nads_by_ns["*"] = {meta(d)[1] for d in nads}
        for i in infras:
            nads_by_ns.setdefault(meta(i)[0], set())
    views = [infra_view(i, [r for r in ranges if meta(r)[0] == meta(i)[0]], nads_by_ns) for i in infras]
    views.sort(key=lambda v: (v["namespace"], v["name"]))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"infras": {"total": len(views), "omitted": omitted, "items": shown,
                       "ipamRangesRead": rstate == "ok", "networkAttachmentDefinitionsRead": nstate == "ok"}}
