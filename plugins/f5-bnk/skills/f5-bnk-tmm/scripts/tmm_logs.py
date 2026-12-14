# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.clock import reference_time
from f5_bnk.kube import meta
from f5_bnk.logs import fetch, summarize, validate_since, window
from f5_bnk.tmm import TMM_CONTAINER, node_of, tmm_pods


def main(ctx, namespace="", pod="", container=TMM_CONTAINER, since="1h", tail=1000):
    since = validate_since(since)
    now = reference_time(ctx)
    pods = tmm_pods(ctx, namespace, pod)
    rows, all_entries = [], []
    for p in pods[: ctx.settings.max_pods]:
        ns, name = meta(p)
        entries, err = fetch(ctx, ns, name, container, since, tail)
        if err:
            ctx.error(err[0], f"logs of {ns}/{name}/{container}: {err[1]}", scope=f"pod/{ns}/{name}")
        all_entries.extend(entries)
        s = summarize(entries, max_groups=10)
        rows.append({"pod": name, "namespace": ns, "node": node_of(p), "logsRead": err is None,
                     "lines": s["lines"], "byLevel": s["byLevel"], "window": window(entries, now)})
    total = summarize(all_entries, max_groups=ctx.settings.max_groups)
    return {"logs": {"container": container, "since": since, "tmms": rows, "summary": total}}
