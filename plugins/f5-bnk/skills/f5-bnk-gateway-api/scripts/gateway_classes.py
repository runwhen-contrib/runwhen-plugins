# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.gateway import GATEWAYCLASSES, GATEWAYS, gateway_class_view, is_f5_class
from f5_bnk.install import CNEINSTANCES
from f5_bnk.kube import list_items, meta
from f5_bnk.text import first


def main(ctx, all_classes=False):
    classes, _ = list_items(ctx, GATEWAYCLASSES, "", required=True)
    gateways, _ = list_items(ctx, GATEWAYS, "", scope="gateways")
    cnes, cstate = list_items(ctx, CNEINSTANCES, "", scope="cneinstances")
    cne_ns = {meta(c)[0] for c in cnes} if cstate == "ok" else None
    picked = [c for c in classes if all_classes or is_f5_class(c)]
    views = sorted((gateway_class_view(c, gateways, cne_ns) for c in picked), key=lambda v: v["name"])
    shown, omitted = first(views, ctx.settings.max_items)
    return {"gatewayClasses": {"total": len(views), "omitted": omitted, "items": shown,
                               "nonF5Classes": len(classes) - len([c for c in classes if is_f5_class(c)])}}
