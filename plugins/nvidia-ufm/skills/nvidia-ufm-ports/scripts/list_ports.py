# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from nvidia_ufm_base.ports import list_ports


def main(ctx, system="", active="", high_ber_only=False, problems_only=False, include_cable=False):
    return {
        "ports": list_ports(ctx, system, active, high_ber_only, problems_only, include_cable, ctx.settings.max_items)
    }
