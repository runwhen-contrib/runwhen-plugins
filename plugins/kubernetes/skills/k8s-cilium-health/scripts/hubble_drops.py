# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_cilium_health.budget import Budget
from k8s_cilium_health.common import parse_duration, setting_int
from k8s_cilium_health.errors import RwError
from k8s_cilium_health.fetch import (
    agent_exec,
    exec_error,
    first_ready,
    load_agent_pods,
    load_daemonset,
    policy_target,
)
from k8s_cilium_health.hubble import group_drops, parse_lines, since_arg
from k8s_cilium_health.inputs import object_name
from k8s_cilium_health.pods import pod_ready

EXEC_SECONDS = 40
BUDGET_SECONDS = 100  # inside the task's 120s timeout


def observe_args(seconds, max_flows, namespace, server):
    args = ["hubble", "observe", "--verdict", "DROPPED", "-o", "json", "--since", since_arg(seconds)]
    args += ["--last", str(max_flows)]
    if namespace:
        args += ["--namespace", namespace]
    if server:
        args += ["--server", server]
    return args


def main(ctx, since="1h", node="", namespace=""):
    budget = Budget(BUDGET_SECONDS)
    seconds = parse_duration(since, "since", 60, 86400)
    wanted = object_name(node, "node")
    _type, namespace = policy_target(ctx, namespace)
    settings = ctx.settings
    max_flows = setting_int(settings, "max_flows", 1, 20000)
    max_agents = setting_int(settings, "max_agents", 1, 500)
    daemonset = load_daemonset(ctx, settings)
    pods = load_agent_pods(ctx, settings, daemonset, wanted)
    server = "" if wanted else (settings.hubble_relay_server or "").strip()
    if wanted:
        if not pods:
            raise RwError("not_found", f"no Cilium agent pod runs on node {wanted!r}")
        chosen, mode = [p for p in pods if pod_ready(p)][:1], "agent"
    elif server:
        first = first_ready(pods)
        chosen, mode = ([first] if first else []), "relay"
    else:
        chosen, mode = [p for p in pods if pod_ready(p)][:max_agents], "agents"
    if not chosen:
        raise RwError("unreachable", "no Cilium agent pod is ready to run hubble in")
    args = observe_args(seconds, max_flows, namespace, server)
    flows, other, asked, capped, failures = [], 0, [], False, []
    for pod in chosen:
        name = pod["metadata"]["name"]
        try:
            timeout = budget.timeout(EXEC_SECONDS)
        except RwError as exc:
            failures.append(exc)
            ctx.error(exc.code, f"{name}: {exc.message}", scope=f"pods/{name}")
            continue
        out, err = agent_exec(ctx, settings, pod, args, timeout)
        if err is not None:
            err = exec_error(err, f"hubble observe in {name}")
            failures.append(err)
            if mode != "agents":
                raise RwError(
                    err.code,
                    err.message,
                    hint="check hubble-relay (kubernetes:k8s-cilium-health/agent-status) or set the "
                    "hubbleRelayServer setting empty to ask each agent",
                )
            ctx.error(err.code, err.message, scope=f"pods/{name}")
            continue
        got, skipped = parse_lines(out)
        asked.append(name)
        capped = capped or len(got) >= max_flows
        flows += got
        other += skipped
    if not asked:
        first = failures[0]
        raise RwError(first.code, first.message)
    groups, reasons = group_drops(flows, settings.max_items)
    return {
        "drops": {
            "total": sum(r["count"] for r in reasons),
            "byReason": reasons,
            "groups": groups,
            "linesNotFlows": other,
            "reachedMaxFlows": capped,
        },
        "source": {
            "mode": mode,
            "server": server or None,
            "node": wanted,
            "namespace": namespace,
            "since": since_arg(seconds),
            "pods": asked,
        },
    }
