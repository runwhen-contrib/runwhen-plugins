# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.debugapi import QKVIEWS, qkview_view
from f5_bnk.kube import list_items
from f5_bnk.text import first


def main(ctx):
    items, _ = list_items(ctx, QKVIEWS, "", required=True)
    views = sorted((qkview_view(o) for o in items), key=lambda v: (v["createdAt"] or "", v["id"]), reverse=True)
    shown, omitted = first(views, ctx.settings.max_items)
    return {"qkviews": {"total": len(views), "omitted": omitted, "items": shown,
                        "notCompleted": [v["id"] for v in views if v["phase"] not in ("Completed", None)]}}
