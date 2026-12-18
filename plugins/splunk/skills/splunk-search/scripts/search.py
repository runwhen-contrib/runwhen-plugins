# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from splunk_base.search import run_search


def main(ctx, query, earliest="-24h", latest="now", max_results=100):
    settings = ctx.settings
    return {
        "results": run_search(ctx, query, earliest, latest, max_results, settings.max_bytes, settings.search_timeout)
    }
