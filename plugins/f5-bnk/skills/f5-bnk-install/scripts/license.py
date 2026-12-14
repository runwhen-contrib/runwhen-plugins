# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.clock import reference_time
from f5_bnk.install import CWC_DEPLOYMENTS, LICENSES, cwc_facts, license_view
from f5_bnk.kube import container_states, deployment_pods, list_items, meta, pod_ready
from f5_bnk.logs import fetch, summarize, validate_since, window
from f5_bnk.text import first


def _main_container(pod):
    names = [c.get("name") for c in (pod.get("spec") or {}).get("containers") or []]
    return next((n for n in names if n and (n.startswith("f5-spk-cwc") or n == "cwc")), names[0] if names else None)


def main(ctx, namespace="", since="24h", tail=2000):
    since = validate_since(since)
    now = reference_time(ctx)
    s = ctx.settings
    items, _ = list_items(ctx, LICENSES, namespace, required=True)
    views = sorted((license_view(o, now, s.license_expiry_warning_days, s.telemetry_overdue_days) for o in items),
                   key=lambda v: (v["namespace"], v["name"]))
    # The CWC (Cluster Wide Controller) runs beside the License, in the CNE core namespace.
    cwc_namespaces = sorted({v["namespace"] for v in views}) or ([namespace] if namespace else [])
    pods_out = []
    for ns in cwc_namespaces:
        pods = [p for _, ps in deployment_pods(ctx, ns, CWC_DEPLOYMENTS) for p in ps]
        for pod in pods:
            pname = meta(pod)[1]
            container = _main_container(pod)
            entries, err = fetch(ctx, ns, pname, container, since, tail)
            if err:
                ctx.error(err[0], f"logs of {ns}/{pname}: {err[1]}", scope=f"pod/{ns}/{pname}")
            pods_out.append({
                "namespace": ns,
                "pod": pname,
                "container": container,
                "ready": pod_ready(pod),
                "restarts": sum(c["restarts"] for c in container_states(pod)),
                "logsRead": err is None,
                "window": window(entries, now),
                "facts": cwc_facts(entries),
                "summary": summarize(entries, max_groups=20),
            })
    shown, omitted = first(views, s.max_items)
    return {
        "licenses": {"total": len(views), "omitted": omitted, "items": shown},
        "cwc": {"since": since, "pods": pods_out, "found": bool(pods_out)},
    }
