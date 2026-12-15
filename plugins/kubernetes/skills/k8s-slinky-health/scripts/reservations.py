# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_slinky_health.clock import reference_time
from k8s_slinky_health.common import cap
from k8s_slinky_health.fetch import controller_pod, load_pods, namespace_target, pod_index, scontrol
from k8s_slinky_health.slurm import job_view, parse_records, reservation_view


def main(ctx):
    namespace = namespace_target(ctx)
    pods = load_pods(ctx, namespace)
    pod = controller_pod(pods)
    now = reference_time(ctx)
    records = parse_records(scontrol(ctx, namespace, pod, "show", "reservation"))
    jobs = [job_view(r, now) for r in parse_records(scontrol(ctx, namespace, pod, "show", "job"))] if records else []
    index = pod_index(pods)
    views = [reservation_view(r, now, jobs, index, ctx.settings.reservation_hours_threshold) for r in records]
    views.sort(key=lambda r: (r["state"] != "ACTIVE", not r["durationAtOrAboveThreshold"], r["name"] or ""))
    return {
        "reservations": cap(views, ctx.settings.max_items),
        "counts": {
            "reservations": len(views),
            "active": sum(1 for r in views if r["state"] == "ACTIVE"),
            "atOrAboveThreshold": sum(1 for r in views if r["durationAtOrAboveThreshold"]),
            "gpusReserved": sum(r["gpus"] or 0 for r in views if r["state"] == "ACTIVE"),
            "runningJobs": sum(len(r["runningJobs"]) for r in views),
        },
        "controllerPod": pod["metadata"]["name"],
    }
