# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

import os

from netcool_base.check import check


def main(ctx, rules):
    # Both are non-secret materialized values; a replayed fixture has neither, so the comparison is skipped.
    return check(
        ctx,
        list(rules),
        configured_objectserver=os.environ.get("NETCOOL_OBJECTSERVER", ""),
        username=os.environ.get("NETCOOL_USERNAME", ""),
    )
