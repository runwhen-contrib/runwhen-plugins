# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from linux_ssh.explore import run_command
from linux_ssh.ssh import target_of
from linux_ssh.util import int_setting


def main(ctx, command, as_root=False):
    max_lines = int_setting(ctx.settings, "max_output_lines", 2000, 1, 20000)
    max_bytes = int_setting(ctx.settings, "max_output_bytes", 200000, 1000, 2000000)
    return {"result": run_command(ctx, target_of(ctx.resource), command, as_root, max_lines, max_bytes)}
