# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_dynamo_health.budget import Budget
from k8s_dynamo_health.common import cap, matches_selector, setting_int
from k8s_dynamo_health.errors import RwError
from k8s_dynamo_health.fetch import load_pods, namespace_target, read_log
from k8s_dynamo_health.inputs import workload_ref
from k8s_dynamo_health.logs import compile_patterns, merge, scan
from k8s_dynamo_health.pods import pod_sort_key, pod_view
from k8s_dynamo_health.project import WORKLOAD, kubectl_projected

LOG_SECONDS = 20
BUDGET_SECONDS = 100  # inside the task's 120s timeout
UNAVAILABLE = (
    "waiting to start",
    "previous terminated container",
    "is not valid for pod",
    "containercreating",
    "does not have a host assigned",
)


def load_targets(ctx, namespace, ref):
    if ref:
        resource, name = ref
        return [kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", resource, name)]
    out = []
    for resource in ("deployments.apps", "statefulsets.apps"):
        out += kubectl_projected(ctx, WORKLOAD, "-n", namespace, "get", resource, many=True)["items"]
    return sorted(out, key=lambda w: (w.get("kind") or "", w["metadata"]["name"]))


def main(ctx, workload="", tail_lines=500, previous=True):
    budget = Budget(BUDGET_SECONDS)
    ref = workload_ref(workload)
    if isinstance(tail_lines, bool) or not isinstance(tail_lines, int) or not 1 <= tail_lines <= 5000:
        raise RwError("invalid_input", f"tailLines must be an integer from 1 to 5000, got {tail_lines!r}")
    namespace = namespace_target(ctx)
    settings = ctx.settings
    max_pods = setting_int(settings, "max_pods", 1, 200)
    patterns = compile_patterns(settings.patterns)
    targets = load_targets(ctx, namespace, ref)
    pods = load_pods(ctx, namespace)
    chosen = []
    for w in targets:
        selector = (w.get("spec") or {}).get("selector")
        mine = [p for p in pods if selector and matches_selector(p["metadata"].get("labels"), selector)]
        mine.sort(key=lambda p: pod_sort_key(pod_view(p)))
        chosen += [(w["metadata"]["name"], p) for p in mine]
    matches, streams, read, failures = {}, [], 0, []
    for wname, pod in chosen:
        if read >= max_pods:
            break
        read += 1
        pname = pod["metadata"]["name"]
        if not (pod.get("spec") or {}).get("nodeName"):
            streams.append({"workload": wname, "pod": pname, "container": None, "previous": False, "lines": 0,
                            "matches": 0, "unavailable": "the pod is not scheduled to a node: it has no log"})
            continue
        restarts = {cs.get("name"): int(cs.get("restartCount") or 0) for cs in (pod.get("status") or {}).get("containerStatuses") or []}
        for container in [c["name"] for c in (pod.get("spec") or {}).get("containers") or []]:
            for prev in ((False, True) if previous and restarts.get(container) else (False,)):
                row = {"workload": wname, "pod": pname, "container": container, "previous": prev, "lines": 0, "matches": 0, "unavailable": None}
                streams.append(row)
                try:
                    timeout = budget.timeout(LOG_SECONDS)
                except RwError as exc:
                    row["unavailable"] = exc.message
                    failures.append((exc.code, exc.message))
                    ctx.error(exc.code, f"{pname}/{container}: {exc.message}", scope=f"pods/{pname}")
                    continue
                text, err = read_log(ctx, namespace, pname, container, tail_lines, prev, timeout)
                if err is not None:
                    code, message = err
                    row["unavailable"] = message
                    if not any(u in message.lower() for u in UNAVAILABLE):
                        failures.append((code, message))
                        ctx.error(code, f"logs of {pname}/{container}: {message}"[:1024], scope=f"pods/{pname}")
                    continue
                row["lines"], found = scan(text, patterns)
                row["matches"] = sum(h["count"] for h in found.values())
                merge(matches, wname, pname, found)
    if streams and all(s["unavailable"] for s in streams) and failures:
        raise RwError(failures[0][0], failures[0][1][:1024])
    rows = sorted(matches.values(), key=lambda r: (-r["count"], r["workload"], r["category"]))
    return {
        "matches": cap(rows, settings.max_items),
        "streams": cap(streams, settings.max_items),
        "counts": {
            "workloads": len(targets),
            "pods": len(chosen),
            "podsRead": read,
            "streams": len(streams),
            "linesRead": sum(s["lines"] for s in streams),
            "matches": sum(r["count"] for r in rows),
        },
    }
