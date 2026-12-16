# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.errors import RwError
from f5_bnk.gateway import GATEWAYCLASSES, GATEWAYS, gateway_view
from f5_bnk.kube import get_item, key, list_items, meta
from f5_bnk.network import GATEWAYSETTINGS, IPAMS, ipam_view


def _target_gateway(ctx, gateway):
    """(namespace, name) of the Gateway: the target resource, else the `gateway` input ns/name."""
    rtype = getattr(ctx.resource, "type", "") or ""
    if rtype.endswith("/gateway"):
        return ctx.resource.namespace, ctx.resource.name
    if gateway and "/" in gateway:
        ns, name = gateway.split("/", 1)
        return ns, name
    raise RwError("invalid_input", "target a kubernetes/gateway resource, or pass gateway as namespace/name")


def main(ctx, gateway=""):
    ns, name = _target_gateway(ctx, gateway)
    gw, state = get_item(ctx, GATEWAYS, name, ns, scope="gateways")
    if state == "not_found":
        raise RwError("not_found", f"Gateway {ns}/{name} not found")
    if state == "absent":
        raise RwError("dependency", "the cluster does not serve gateways.gateway.networking.k8s.io")
    if gw is None:
        raise RwError("permission_denied", f"not allowed to get Gateway {ns}/{name}")
    settings, _ = list_items(ctx, GATEWAYSETTINGS, ns, scope="gatewaysettings")
    ipams, _ = list_items(ctx, IPAMS, "", scope="ipams")
    classes, _ = list_items(ctx, GATEWAYCLASSES, "", scope="gatewayclasses")
    view = gateway_view(gw, {key(s): s for s in settings}, [ipam_view(i) for i in ipams],
                        {meta(c)[1]: c for c in classes})
    return {"gateway": view}
