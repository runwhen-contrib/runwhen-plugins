# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from prometheus_base.query import range_query


def main(ctx, query, start="1h", end="", step=""):
    s = ctx.settings
    return {"result": range_query(ctx, query, start, end, step, s.max_range_series, s.max_points)}
