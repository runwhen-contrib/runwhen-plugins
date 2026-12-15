# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_slinky_health.clock import reference_time
from k8s_slinky_health.common import cap
from k8s_slinky_health.fetch import controller_pod, load_pods, namespace_target, scontrol
from k8s_slinky_health.slurm import job_sort_key, job_view, parse_records


def main(ctx):
    namespace = namespace_target(ctx)
    pod = controller_pod(load_pods(ctx, namespace))
    now = reference_time(ctx)
    jobs = sorted((job_view(r, now) for r in parse_records(scontrol(ctx, namespace, pod, "show", "job"))), key=job_sort_key)
    states = {}
    for j in jobs:
        states[j["state"]] = states.get(j["state"], 0) + 1
    return {
        "jobs": cap(jobs, ctx.settings.max_items),
        "counts": {
            "jobs": len(jobs),
            "byState": [{"state": k, "count": v} for k, v in sorted(states.items(), key=lambda kv: str(kv[0]))],
            "gpusRunning": sum(j["gpus"] or 0 for j in jobs if j["state"] == "RUNNING"),
            "inReservations": sum(1 for j in jobs if j["reservation"]),
        },
        "controllerPod": pod["metadata"]["name"],
    }
