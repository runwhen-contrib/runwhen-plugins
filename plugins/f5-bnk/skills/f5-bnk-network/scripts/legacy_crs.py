# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.kube import list_items
from f5_bnk.network import LEGACY, legacy_view
from f5_bnk.text import first


def main(ctx, namespace=""):
    views, kinds = [], {}
    for kind, resource in LEGACY:
        items, state = list_items(ctx, resource, namespace, scope=resource)
        kinds[kind] = {"absent": "not served", "denied": "forbidden"}.get(state, len(items))
        views.extend(legacy_view(kind, o) for o in items)
    views.sort(key=lambda v: (v["kind"], v["namespace"], v["name"]))
    shown, omitted = first(views, ctx.settings.max_items)
    return {"legacy": {"total": len(views), "omitted": omitted, "items": shown, "byKind": kinds,
                       "notReady": [f"{v['kind']} {v['namespace']}/{v['name']}" for v in views if v["ready"] is False]}}
