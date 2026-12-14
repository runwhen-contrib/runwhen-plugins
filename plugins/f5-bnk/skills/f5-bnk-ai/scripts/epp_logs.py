# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.ai import F5EPPS, epp_log_facts
from f5_bnk.clock import reference_time
from f5_bnk.errors import RwError
from f5_bnk.kube import deployment_pods, list_items, meta, pod_ready
from f5_bnk.logs import fetch, summarize, validate_since, window


def main(ctx, namespace="", epp="", since="1h", tail=2000):
    since = validate_since(since)
    now = reference_time(ctx)
    epps, _ = list_items(ctx, F5EPPS, namespace, required=True)
    if epp:
        epps = [e for e in epps if meta(e)[1] == epp]
        if not epps:
            raise RwError("not_found", f"no F5EPP named {epp!r}" + (f" in {namespace}" if namespace else ""))
    out = []
    for e in sorted(epps, key=lambda x: meta(x)):
        ens, ename = meta(e)
        dep = ((e.get("status") or {}).get("refs") or {}).get("deployment") or f"{(e.get('spec') or {}).get('poolRef', {}).get('name')}-epp"
        mine = next((ps for d, ps in deployment_pods(ctx, ens, (dep,)) if meta(d)[1] == dep), [])
        entries_all = []
        pods_out = []
        for p in mine[: ctx.settings.max_pods]:
            pname = meta(p)[1]
            containers = [c.get("name") for c in (p.get("spec") or {}).get("containers") or []]
            container = next((c for c in containers if c and "epp" in c), containers[0] if containers else None)
            entries, err = fetch(ctx, ens, pname, container, since, tail)
            if err:
                ctx.error(err[0], f"logs of {ens}/{pname}: {err[1]}", scope=f"pod/{ens}/{pname}")
            entries_all.extend(entries)
            pods_out.append({"pod": pname, "container": container, "ready": pod_ready(p), "logsRead": err is None,
                             "lines": len(entries)})
        out.append({"namespace": ens, "epp": ename, "deployment": dep, "pods": pods_out,
                    "window": window(entries_all, now), "facts": epp_log_facts(entries_all),
                    "summary": summarize(entries_all, max_groups=25)})
    return {"eppLogs": {"since": since, "items": out}}
