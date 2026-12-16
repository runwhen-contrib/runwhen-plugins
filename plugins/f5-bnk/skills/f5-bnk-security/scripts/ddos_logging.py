# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.kube import list_items, meta
from f5_bnk.security import EXTENSION_RESOURCES, HSLPUBS, SECPOLICIES, ddos_view, hslpub_view, log_profile_view


def main(ctx, namespace=""):
    hsl, _ = list_items(ctx, HSLPUBS, namespace, scope="f5-big-log-hslpubs")
    ddos, dstate = list_items(ctx, EXTENSION_RESOURCES["F5BigDdosGlobal"], namespace, scope="f5-big-ddos-globals")
    profiles, pstate = list_items(ctx, EXTENSION_RESOURCES["F5BigLogProfile"], namespace, scope="f5-big-log-profiles")
    secp, _ = list_items(ctx, SECPOLICIES, "", scope="secpolicies")
    if dstate == "absent" and pstate == "absent":
        from f5_bnk.errors import RwError
        raise RwError("dependency", "the cluster serves neither f5-big-ddos-globals nor f5-big-log-profiles (k8s.f5net.com)")
    hsl_names = {}
    for h in hsl:
        hsl_names.setdefault(meta(h)[0], set()).add(meta(h)[1])
    attached_by = {}
    for s in secp:
        sns, sname = meta(s)
        targets = [f"{t.get('kind')}/{t.get('name')}" for t in (s.get("spec") or {}).get("targetRefs") or []]
        for e in (s.get("spec") or {}).get("extensionRefs") or []:
            attached_by.setdefault((sns, e.get("name")), []).append(f"{sname} -> {', '.join(targets)}")
    n = ctx.settings.max_items
    return {"ddosLogging": {
        "ddosGlobals": sorted((ddos_view(d, hsl_names, attached_by) for d in ddos), key=lambda v: (v["namespace"], v["name"]))[:n],
        "logProfiles": sorted((log_profile_view(p, hsl_names, attached_by) for p in profiles), key=lambda v: (v["namespace"], v["name"]))[:n],
        "hslPublishers": sorted((hslpub_view(h) for h in hsl), key=lambda v: (v["namespace"], v["name"]))[:n],
    }}
