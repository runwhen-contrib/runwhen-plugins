# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from linux_ssh.ib import list_ib_ports
from linux_ssh.ssh import target_of
from linux_ssh.util import int_setting


def main(ctx, ca=""):
    expected = int_setting(ctx.settings, "expected_rate_gbps", 0, 0, 10000)
    return {"ports": list_ib_ports(ctx, target_of(ctx.resource), (ca or "").strip(), expected)}
