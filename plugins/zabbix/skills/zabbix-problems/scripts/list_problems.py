# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from zabbix_base.problems import list_problems
from zabbix_base.util import boolean


def main(ctx, severity="", min_severity="", host="", host_group="", tag="", acknowledged="", recent=False,
         since="", limit=50):
    return {
        "problems": list_problems(
            ctx, severity, min_severity, host, host_group, tag, boolean(acknowledged, "acknowledged"),
            bool(recent), since, limit,
        )
    }
