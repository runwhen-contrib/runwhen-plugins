# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.bgp import GLOBALROUTINGCONFIGS, ROUTINGCONFIGS, compare_sessions, expected_peers, global_view, routing_config_view
from f5_bnk.errors import RwError
from f5_bnk.kube import list_items, meta
from f5_bnk.tables import parse_bgp_summary
from f5_bnk.tmm import ROUTING_CONTAINER, exec_in, is_running, node_of, tmm_pods

COMMAND = ["cmlsh", "-e", "show bgp summary"]


def main(ctx, namespace="", pod=""):
    pods = tmm_pods(ctx, namespace, pod)
    globals_, gstate = list_items(ctx, GLOBALROUTINGCONFIGS, namespace, scope="globalroutingconfigs")
    rcs, _ = list_items(ctx, ROUTINGCONFIGS, namespace, scope="routingconfigs")
    gviews = [global_view(g, set(), None) for g in globals_]
    rviews = [routing_config_view(r, set(), None) for r in rcs]
    out, answered = [], 0
    for p in pods[: ctx.settings.max_pods]:
        ns, name = meta(p)
        node = node_of(p)
        row = {"pod": name, "namespace": ns, "node": node, "running": is_running(p)}
        if not row["running"]:
            ctx.error("dependency", f"TMM pod {ns}/{name} is not running", scope=f"pod/{ns}/{name}")
            out.append(row)
            continue
        text, err = exec_in(ctx, ns, name, ROUTING_CONTAINER, COMMAND)
        if err:
            ctx.error(err[0], err[1], scope=f"pod/{ns}/{name}")
            out.append(row)
            continue
        answered += 1
        summary = parse_bgp_summary(text)
        expected = expected_peers(node, gviews, rviews)
        sessions, unexpected = compare_sessions(summary, expected)
        default_vrf = [s for s in sessions if not s["vrf"]]
        row.update({
            "routerId": summary["routerId"],
            "localAs": summary["localAs"],
            "neighbors": summary["neighbors"],
            "establishedSessions": summary["establishedSessions"],
            "totalNeighbors": summary["totalNeighbors"],
            "configuredPeers": sessions,
            "configuredNotEstablished": [s["address"] for s in default_vrf if s["established"] is not True],
            "unexpectedNeighbors": [n["address"] for n in unexpected],
            "prefixesReceived": sum(n["prefixesReceived"] or 0 for n in summary["neighbors"]),
        })
        out.append(row)
    if pods and not answered:
        raise RwError("dependency", f"{' '.join(COMMAND)} answered in none of the {len(pods[: ctx.settings.max_pods])} TMM pods asked; see the scoped errors")
    if len(pods) > ctx.settings.max_pods:
        ctx.error("invalid_input", f"{len(pods) - ctx.settings.max_pods} TMM pods not asked (maxPods)", scope="pods/not-asked")
    return {"bgp": {
        "tmms": out,
        "tmmsWithIdleSessions": [r["pod"] for r in out if r.get("configuredNotEstablished")],
        "routingConfigRead": gstate == "ok",
    }}
