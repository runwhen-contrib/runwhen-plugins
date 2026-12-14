# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.clock import reference_time
from f5_bnk.errors import RwError
from f5_bnk.install import CNEINSTANCES
from f5_bnk.kube import deployment_pods, list_items, meta, pod_ready
from f5_bnk.logs import fetch, summarize, validate_since, window

CONTROLLER_PREFIXES = ("f5-cne-controller", "f5ingress-f5ingress")
WATCH = ("license is not activated", "tmm pod with", "unable to update tmm grpc", "evicting the tmm",
         "grpc endpoint scaled down", "error while updating status")


def main(ctx, namespace="", since="1h", tail=2000):
    since = validate_since(since)
    now = reference_time(ctx)
    namespaces = [namespace] if namespace else sorted({meta(c)[0] for c in list_items(ctx, CNEINSTANCES, "", scope="cneinstances")[0]})
    ctrl = [p for ns in namespaces for _, ps in deployment_pods(ctx, ns, CONTROLLER_PREFIXES) for p in ps]
    if not ctrl:
        raise RwError("not_found", "no f5-cne-controller pod" + (f" in {namespace}" if namespace else " in a CNEInstance namespace"))
    rows, entries_all = [], []
    for p in ctrl:
        ns, name = meta(p)
        containers = [c.get("name") for c in (p.get("spec") or {}).get("containers") or []]
        container = next((c for c in containers if c in ("f5-cne-controller", "f5ingress")), containers[0])
        entries, err = fetch(ctx, ns, name, container, since, tail)
        if err:
            ctx.error(err[0], f"logs of {ns}/{name}: {err[1]}", scope=f"pod/{ns}/{name}")
        entries_all.extend(entries)
        rows.append({"pod": name, "namespace": ns, "container": container, "ready": pod_ready(p),
                     "logsRead": err is None, "lines": len(entries), "window": window(entries, now)})
    by_status, failed = {}, {}
    for e in entries_all:
        f = e.get("fields") or {}
        st = f.get("CrStatus")
        if st:
            by_status[st] = by_status.get(st, 0) + 1
        if st in ("Failed", "Waiting"):
            k = (f.get("CrKind"), f.get("AppNS"), f.get("CrName"), st)
            failed[k] = failed.get(k, 0) + 1
    watched = [e for e in entries_all if any(w in (e.get("message") or "").lower() for w in WATCH)]
    return {"controller": {
        "since": since,
        "pods": rows,
        "crStatus": by_status,
        "crsNotSucceeding": [{"kind": k[0], "namespace": k[1], "name": k[2], "status": k[3], "count": v}
                             for k, v in sorted(failed.items(), key=lambda kv: -kv[1])][: ctx.settings.max_groups],
        "watchedMessages": summarize(watched, max_groups=20)["groups"],
        "summary": summarize(entries_all, max_groups=ctx.settings.max_groups),
    }}
