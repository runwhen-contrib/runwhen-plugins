# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.gateway import GATEWAYS
from f5_bnk.kube import list_items, meta
from f5_bnk.network import GATEWAYSETTINGS, INFRAS, gateway_settings_view, infra_ipams
from f5_bnk.text import first


def _namespace(ctx, namespace):
    rtype = getattr(ctx.resource, "type", "") or ""
    if not namespace and rtype.endswith("/namespace"):
        return ctx.resource.name
    return namespace


def main(ctx, namespace=""):
    ns = _namespace(ctx, namespace)
    settings, _ = list_items(ctx, GATEWAYSETTINGS, ns, required=True)
    infras, istate = list_items(ctx, INFRAS, "", scope="infras")
    gateways, _ = list_items(ctx, GATEWAYS, ns, scope="gateways")
    ipams = infra_ipams(infras)
    views = sorted((gateway_settings_view(o, ipams, gateways) for o in settings),
                   key=lambda v: (v["namespace"], v["name"]))
    if istate != "ok":
        for v in views:
            v["unresolved"] = [u for u in v["unresolved"] if u["kind"] != "ipam"]
    shown, omitted = first(views, ctx.settings.max_items)
    return {"gatewaySettings": {"total": len(views), "omitted": omitted, "items": shown,
                                "infraRead": istate == "ok", "namespace": ns or None}}
