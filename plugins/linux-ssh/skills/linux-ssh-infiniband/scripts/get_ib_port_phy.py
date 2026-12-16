# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from linux_ssh.ib import PHY_THRESHOLD_DEFAULTS, THRESHOLD_DEFAULTS, ber, get_ib_port_phy
from linux_ssh.errors import RwError
from linux_ssh.ssh import target_of
from linux_ssh.util import int_setting, num_setting, setting


def ber_setting(ctx, name, camel, default):
    value = ber(setting(ctx.settings, name, default))
    if value is None or not 0 <= value <= 1:
        raise RwError("invalid_input", f"setting {camel} must be a BER such as 1E-12")
    return value


def main(ctx, ca="", eye=False):
    thresholds = {name: int_setting(ctx.settings, name, default, 0, 4294967295) for name, default in THRESHOLD_DEFAULTS.items()}
    thresholds["max_effective_ber"] = ber_setting(ctx, "max_effective_ber", "maxEffectiveBer", "1E-12")
    thresholds["max_raw_ber"] = ber_setting(ctx, "max_raw_ber", "maxRawBer", "1E-8")
    thresholds["min_rx_power_dbm"] = num_setting(ctx.settings, "min_rx_power_dbm", PHY_THRESHOLD_DEFAULTS["min_rx_power_dbm"], -40, 10)
    return {"phy": get_ib_port_phy(ctx, target_of(ctx.resource), (ca or "").strip(), bool(eye), thresholds)}
