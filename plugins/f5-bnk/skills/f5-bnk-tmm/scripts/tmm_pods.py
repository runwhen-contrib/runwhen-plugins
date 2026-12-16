# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.kube import container_states, list_items, meta, pod_ready
from f5_bnk.tmm import TMM_SELECTOR, node_of, tmm_pods


def main(ctx, namespace=""):
    pods = tmm_pods(ctx, namespace)
    nodes, nstate = list_items(ctx, "nodes", "", selector=TMM_SELECTOR, scope="nodes")
    sets, _ = list_items(ctx, "daemonsets.apps", namespace, selector=TMM_SELECTOR, scope="daemonsets")
    if not sets:
        sets, _ = list_items(ctx, "daemonsets.apps", namespace or meta(pods[0])[0], scope="daemonsets")
        sets = [d for d in sets if meta(d)[1] == "f5-tmm"]
    rows = []
    for p in pods:
        ns, name = meta(p)
        containers = container_states(p)
        rows.append({"namespace": ns, "pod": name, "node": node_of(p), "phase": (p.get("status") or {}).get("phase"),
                     "ready": pod_ready(p), "podIp": (p.get("status") or {}).get("podIP"),
                     "startedAt": (p.get("status") or {}).get("startTime"),
                     "containers": containers,
                     "containersNotReady": [c["name"] for c in containers if not c["ready"]],
                     "restarts": sum(c["restarts"] for c in containers),
                     "lastTerminations": [{"container": c["name"], "reason": c["lastTerminationReason"],
                                           "exitCode": c["lastExitCode"], "finishedAt": c["lastFinishedAt"]}
                                          for c in containers if c["lastTerminationReason"]]})
    node_rows = []
    pod_nodes = {r["node"] for r in rows}
    for n in nodes:
        name = meta(n)[1]
        conds = {c.get("type"): c.get("status") for c in (n.get("status") or {}).get("conditions") or []}
        info = (n.get("status") or {}).get("nodeInfo") or {}
        node_rows.append({"node": name, "ready": conds.get("Ready") == "True", "arch": info.get("architecture"),
                          "kubelet": info.get("kubeletVersion"), "hasTmmPod": name in pod_nodes,
                          "unschedulable": bool((n.get("spec") or {}).get("unschedulable")),
                          "pressure": sorted(k for k, v in conds.items() if k != "Ready" and v == "True")})
    ds_rows = [{"namespace": meta(d)[0], "name": meta(d)[1],
                **{k: (d.get("status") or {}).get(k) for k in ("desiredNumberScheduled", "currentNumberScheduled",
                                                               "numberReady", "updatedNumberScheduled",
                                                               "numberAvailable", "numberUnavailable", "numberMisscheduled")}}
               for d in sets]
    return {"tmm": {"pods": rows, "daemonSets": ds_rows, "tmmNodes": node_rows if nstate == "ok" else None,
                    "tmmNodesWithoutPod": [n["node"] for n in node_rows if not n["hasTmmPod"]],
                    "podsNotReady": [r["pod"] for r in rows if not r["ready"]],
                    "restartsTotal": sum(r["restarts"] for r in rows)}}
