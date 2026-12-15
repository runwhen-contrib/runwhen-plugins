# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from linux_ssh.ib import THRESHOLD_DEFAULTS, run_ibdiagnet
from linux_ssh.ssh import target_of
from linux_ssh.util import bool_setting, int_setting, parse_duration, setting


def main(ctx, cable_info=False):
    thresholds = {name: int_setting(ctx.settings, name, default, 0, 4294967295) for name, default in THRESHOLD_DEFAULTS.items()}
    enabled = bool_setting(ctx.settings, "fabric_sweep", False)
    timeout = parse_duration(setting(ctx.settings, "ibdiagnet_timeout", "600s"), "ibdiagnetTimeout")
    max_items = int_setting(ctx.settings, "max_items", 200, 1, 5000)
    return {"sweep": run_ibdiagnet(ctx, target_of(ctx.resource), enabled, bool(cable_info), thresholds, timeout, max_items)}
