# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from linux_ssh.ovs import list_ovs_interfaces
from linux_ssh.ssh import target_of
from linux_ssh.util import int_setting


def main(ctx, bridge=""):
    expected = int_setting(ctx.settings, "expected_mtu", 9000, 0, 65535)
    return {"interfaces": list_ovs_interfaces(ctx, target_of(ctx.resource), expected, (bridge or "").strip())}
