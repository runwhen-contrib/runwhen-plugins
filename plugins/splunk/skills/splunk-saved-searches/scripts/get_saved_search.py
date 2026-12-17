# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from splunk_base.saved import get_saved_search


def main(ctx, name, since="-24h", max_runs=50):
    return {"savedSearch": get_saved_search(ctx, name, since, max_runs, ctx.settings.search_timeout)}
