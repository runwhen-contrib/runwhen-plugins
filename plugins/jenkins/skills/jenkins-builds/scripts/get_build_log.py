# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from jenkins_base.builds import get_build_log


def main(ctx, job="", build="", tail_lines=200, match=""):
    return {"log": get_build_log(ctx, job, build, tail_lines, match, ctx.settings.max_bytes)}
