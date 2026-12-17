# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_cilium_health.errors import RwError
from k8s_cilium_health.fetch import load_policies, policy_target
from k8s_cilium_health.inputs import object_name, probe_cidr, probe_fqdn
from k8s_cilium_health.policy import cidr_group_map, policies_output


def main(ctx, cidr="", fqdn="", name="", namespace=""):
    probe, host, wanted = probe_cidr(cidr), probe_fqdn(fqdn), object_name(name, "name")
    _type, namespace = policy_target(ctx, namespace)
    cnps, ccnps, ceps, groups = load_policies(ctx, namespace)
    policies = list(cnps) + list(ccnps or [])
    if wanted:
        policies = [p for p in policies if (p.get("metadata") or {}).get("name") == wanted]
        if not policies:
            where = f"namespace {namespace}" if namespace else "the cluster"
            raise RwError("not_found", f"no Cilium policy named {wanted!r} in {where}")
    views, endpoints, counts = policies_output(
        policies, ceps or [], cidr_group_map(groups), probe, host, ctx.settings.max_items
    )
    return {
        "policies": views,
        "endpoints": None if ceps is None else endpoints,
        "counts": counts,
    }
