# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from f5_bnk.errors import RwError
from f5_bnk.explore import check_command
from f5_bnk.kube import meta
from f5_bnk.tables import parse_bgp_summary, parse_tmctl
from f5_bnk.text import cut
from f5_bnk.tmm import exec_in, is_running, node_of, tmm_pods


def main(ctx, command, namespace="", pod=""):
    container, argv = check_command(command)
    pods = tmm_pods(ctx, namespace, pod)
    target = next((p for p in pods if is_running(p)), None)
    if target is None:
        raise RwError("dependency", "no running TMM pod" + (f" named {pod}" if pod else ""))
    ns, name = meta(target)
    text, err = exec_in(ctx, ns, name, container, argv)
    if err:
        raise RwError(err[0], err[1], scope=f"pod/{ns}/{name}")
    limit = ctx.settings.max_output_bytes
    parsed = None
    if argv[0] == "tmctl":
        parsed = {"tables": parse_tmctl(text, max_rows=500)}
    elif argv[0] == "cmlsh" and "bgp summary" in " ".join(argv):
        parsed = {"bgpSummary": parse_bgp_summary(text)}
    return {"result": {"pod": name, "namespace": ns, "node": node_of(target), "container": container,
                       "argv": argv, "bytes": len(text.encode()), "truncated": len(text.encode()) > limit,
                       "output": cut(text, limit), "parsed": parsed}}
