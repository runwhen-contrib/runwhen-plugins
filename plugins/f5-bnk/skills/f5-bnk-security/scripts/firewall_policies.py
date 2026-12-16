# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.kube import list_items, meta
from f5_bnk.security import (ADDRESSLISTS, EXTENSION_RESOURCES, FWRULELISTS, GLOBALOPTIONS, PORTLISTS, SECPOLICIES,
                             firewall_view, ready)
from f5_bnk.text import first


def main(ctx, namespace=""):
    pols, _ = list_items(ctx, EXTENSION_RESOURCES["F5BigFwPolicy"], namespace, required=True)
    lists = {}
    for tag, resource in (("rulelist", FWRULELISTS), ("address", ADDRESSLISTS), ("port", PORTLISTS)):
        items, _ = list_items(ctx, resource, "", scope=resource)
        for o in items:
            lists.setdefault((tag, meta(o)[1]), set()).add(meta(o)[0])
    secp, _ = list_items(ctx, SECPOLICIES, "", scope="secpolicies")
    attached_by = {}
    for s in secp:
        sns, sname = meta(s)
        targets = [f"{t.get('kind')}/{t.get('name')}" + (f"#{t['sectionName']}" if t.get("sectionName") else "")
                   for t in (s.get("spec") or {}).get("targetRefs") or []]
        for e in (s.get("spec") or {}).get("extensionRefs") or []:
            if e.get("kind") == "F5BigFwPolicy":
                attached_by.setdefault((sns, e.get("name")), []).append(f"{sname} -> {', '.join(targets)}")
    opts, _ = list_items(ctx, GLOBALOPTIONS, "", scope="f5-big-global-optionses")
    globals_ = [{"namespace": meta(o)[0], "name": meta(o)[1], "ready": ready(o),
                 "firewall": (o.get("spec") or {}).get("firewall") or {}} for o in opts]
    views = sorted((firewall_view(p, attached_by, lists) for p in pols), key=lambda v: (v["namespace"], v["name"]))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"firewall": {"total": len(views), "omitted": omitted, "items": shown,
                         "notAttached": [f"{v['namespace']}/{v['name']}" for v in views if not v["attachedBy"]],
                         "notReady": [f"{v['namespace']}/{v['name']}" for v in views if v["ready"] is False],
                         "globalOptions": globals_}}
