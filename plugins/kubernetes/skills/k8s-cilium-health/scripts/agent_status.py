# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_cilium_health.agents import error_entry, parse_status, problem_free
from k8s_cilium_health.budget import Budget
from k8s_cilium_health.common import cap, setting_int
from k8s_cilium_health.errors import RwError
from k8s_cilium_health.fetch import (
    agent_exec,
    exec_error,
    load_agent_pods,
    load_daemonset,
    optional_deployment,
    policy_target,
)
from k8s_cilium_health.inputs import object_name
from k8s_cilium_health.pods import pod_ready, pod_view, workload_view

EXEC_SECONDS = 20
BUDGET_SECONDS = 45  # inside the 60s task timeout


def main(ctx, node=""):
    budget = Budget(BUDGET_SECONDS)
    wanted = object_name(node, "node")
    policy_target(ctx)  # the agent DaemonSet (or a connection or namespace): agents are cluster-wide
    settings = ctx.settings
    max_agents = setting_int(settings, "max_agents", 1, 500)
    daemonset = load_daemonset(ctx, settings)
    pods = load_agent_pods(ctx, settings, daemonset, wanted)
    if wanted and not pods:
        raise RwError("not_found", f"no Cilium agent pod runs on node {wanted!r}")
    operator = optional_deployment(ctx, settings, settings.operator_deployment)
    relay = optional_deployment(ctx, settings, settings.relay_deployment)
    agents, asked = [], 0
    for pod in pods:
        view = pod_view(pod)
        view.update(queried=False, status=None, problemFree=None, error=None)
        name = pod["metadata"]["name"]
        if pod_ready(pod) and asked < max_agents:
            try:
                timeout = budget.timeout(EXEC_SECONDS)
            except RwError as exc:
                view["error"] = error_entry(exc)
                ctx.error(exc.code, f"{name}: {exc.message}", scope=f"pods/{name}")
                agents.append(view)
                continue
            asked += 1
            out, err = agent_exec(ctx, settings, pod, ["cilium-dbg", "status"], timeout)
            if err is not None:
                err = exec_error(err, f"cilium-dbg status in {name}")
                view["error"] = error_entry(err)
                ctx.error(err.code, err.message, scope=f"pods/{name}")
            else:
                view["queried"] = True
                view["status"] = parse_status(out)
                view["problemFree"] = problem_free(view["status"])
        agents.append(view)
    agents.sort(key=lambda a: (a["problemFree"] is not False, a["ready"], a["name"]))
    counts = {
        "agents": len(agents),
        "ready": sum(1 for a in agents if a["ready"]),
        "queried": sum(1 for a in agents if a["queried"]),
        "withProblems": sum(1 for a in agents if a["problemFree"] is False),
        "failed": sum(1 for a in agents if a["error"]),
        "notAsked": sum(1 for a in agents if not a["queried"] and not a["error"]),
    }
    return {
        "daemonSet": workload_view(daemonset),
        "operator": workload_view(operator),
        "relay": workload_view(relay),
        "agents": cap(agents, settings.max_items),
        "counts": counts,
    }
