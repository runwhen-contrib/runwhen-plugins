# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.ai import INFERENCEPOOLS
from f5_bnk.errors import RwError
from f5_bnk.gateway import REFERENCEGRANTS, ROUTE_KINDS, attached, route_view
from f5_bnk.kube import key, list_items, meta
from f5_bnk.text import first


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
    rtype = getattr(ctx.resource, "type", "") or ""
    only = None
    if rtype.endswith("/httproute"):
        only = ("HTTPRoute", ctx.resource.namespace, ctx.resource.name)
    routes = []
    kinds_read = {}
    for kind, resource in ROUTE_KINDS:
        items, state = list_items(ctx, resource, "", scope=resource, required=(kind == "HTTPRoute"))
        kinds_read[kind] = state
        routes.extend((kind, r) for r in items)
    services, sstate = list_items(ctx, "services", "", scope="services")
    pools, pstate = list_items(ctx, INFERENCEPOOLS, "", scope="inferencepools")
    grants, _ = list_items(ctx, REFERENCEGRANTS, "", scope="referencegrants")
    svc_map = {key(s): s for s in services} if sstate == "ok" else None
    pool_set = {key(p) for p in pools} if pstate == "ok" else (set() if pstate == "absent" else None)
    if only:
        target = next((r for k, r in routes if k == "HTTPRoute" and meta(r) == only[1:]), None)
        if target is None:
            raise RwError("not_found", f"HTTPRoute {only[1]}/{only[2]} not found")
        parents = [(p.get("namespace") or only[1], p.get("name")) for p in (target.get("spec") or {}).get("parentRefs") or []]
        views = [route_view("HTTPRoute", target, gns, gname, svc_map, pool_set, grants) for gns, gname in parents]
        scope = f"httproute {only[1]}/{only[2]}"
    else:
        gns, gname = _target_gateway(ctx, gateway)
        views = [route_view(k, r, gns, gname, svc_map, pool_set, grants) for k, r in routes if attached(r, gns, gname)]
        scope = f"gateway {gns}/{gname}"
    views.sort(key=lambda v: (v["kind"], v["namespace"], v["name"]))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"routes": {"for": scope, "total": len(views), "omitted": omitted, "items": shown,
                       "notAccepted": [f"{v['namespace']}/{v['name']}" for v in views
                                       if any(p["accepted"] is False for p in v["parentStatus"])],
                       "withoutParentStatus": [f"{v['namespace']}/{v['name']}" for v in views if not v["hasParentStatus"]],
                       "routeKinds": {k: s for k, s in kinds_read.items()}}}
