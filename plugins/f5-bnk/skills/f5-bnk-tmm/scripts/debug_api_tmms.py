# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.debugapi import TMMS, tmm_facts, tmm_view
from f5_bnk.kube import list_items


def main(ctx, namespace=""):
    items, _ = list_items(ctx, TMMS, namespace, required=True)
    views = sorted((tmm_view(o) for o in items), key=lambda v: (v["node"] or "", v["name"]))
    return {"debugApi": {"items": views[: ctx.settings.max_pods],
                         **tmm_facts(views, ctx.settings.cpu_high_percent)}}
