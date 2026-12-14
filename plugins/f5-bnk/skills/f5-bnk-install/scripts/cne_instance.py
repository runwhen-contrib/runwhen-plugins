# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.install import CNEINSTANCES, cne_instance_view
from f5_bnk.kube import list_items
from f5_bnk.text import first


def main(ctx, namespace=""):
    items, _ = list_items(ctx, CNEINSTANCES, namespace, required=True)
    views = sorted((cne_instance_view(o) for o in items), key=lambda v: (v["namespace"], v["name"]))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"instances": {"total": len(views), "omitted": omitted, "items": shown}}
