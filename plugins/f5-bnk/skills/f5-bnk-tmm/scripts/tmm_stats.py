# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.errors import RwError
from f5_bnk.kube import meta
from f5_bnk.tables import parse_tmctl
from f5_bnk.tmm import DEBUG_CONTAINER, exec_in, is_running, node_of, tmm_pods

TABLES = ("virtual_server_stat", "pool_member_stat", "rst_cause_stat", "doca_flow_entries", "tmm_stat",
          "fw_rule_stat", "dos_stat", "policy_stat", "profile_http_stat", "profile_ext_proc_stat",
          "profile_connpool_stat", "inference_stats", "inference_epp_stats")


def _derive(table, rows):
    """Small facts per known table (the rows stay the source of truth)."""
    if table == "doca_flow_entries":
        flow = [r for r in rows if str(r.get("type")).upper() == "FLOW"]
        return {"flowOffloaded": sum(r.get("offloaded") or 0 for r in flow if isinstance(r.get("offloaded"), int)),
                "flowFails": sum(r.get("fails") or 0 for r in flow if isinstance(r.get("fails"), int)),
                "ports": sorted({r.get("port_id") for r in rows})}
    if table == "rst_cause_stat":
        counted = [r for r in rows if isinstance(r.get("count"), int)]
        top = sorted(counted, key=lambda r: -r["count"])[:10]
        return {"topCauses": [{"cause": r.get("rst_cause") or r.get("cause") or r.get("name"), "count": r["count"]}
                              for r in top]}
    if table == "pool_member_stat":
        state = lambda r: str(r.get("status.availability_state") or r.get("status") or "").lower()
        down = [r for r in rows if state(r) in ("offline", "down", "unavailable")]
        return {"members": len(rows), "membersNotAvailable": len(down),
                "notAvailable": [f"{r.get('pool_name')} {r.get('addr')}:{r.get('port')} {state(r)}" for r in down][:50]}
    return {}


def main(ctx, table="virtual_server_stat", fields="", namespace="", pod=""):
    if table not in TABLES:
        raise RwError("invalid_input", f"table must be one of {', '.join(TABLES)} (use f5-bnk-explore for others)")
    if fields and not all(f.replace(".", "").replace("_", "").isalnum() for f in fields.split(",")):
        raise RwError("invalid_input", "fields is a comma-separated list of column names")
    command = ["tmctl", "-d", "blade", "-w", "999", table] + (["-s", fields] if fields else [])
    pods = tmm_pods(ctx, namespace, pod)
    out, answered = [], 0
    for p in pods[: ctx.settings.max_pods]:
        ns, name = meta(p)
        row = {"pod": name, "namespace": ns, "node": node_of(p)}
        if not is_running(p):
            ctx.error("dependency", f"TMM pod {ns}/{name} is not running", scope=f"pod/{ns}/{name}")
            out.append(row)
            continue
        text, err = exec_in(ctx, ns, name, DEBUG_CONTAINER, command)
        if err:
            ctx.error(err[0], err[1], scope=f"pod/{ns}/{name}")
            out.append(row)
            continue
        answered += 1
        blocks = parse_tmctl(text, max_rows=ctx.settings.max_rows)
        rows = [r for b in blocks for r in b["rows"]]
        row.update({"columns": blocks[0]["columns"] if blocks else [], "rows": rows,
                    "omittedRows": sum(b["omitted"] for b in blocks), "blocks": len(blocks),
                    "derived": _derive(table, rows)})
        out.append(row)
    if pods and not answered:
        raise RwError("dependency", f"tmctl {table} answered in none of the TMM pods asked; see the scoped errors")
    return {"stats": {"table": table, "command": " ".join(command), "tmms": out}}
