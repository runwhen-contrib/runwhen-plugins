# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from splunk_base.indexes import index_activity


def main(ctx, index, by="host", since="-24h", quiet_for="", limit=200):
    return {"activity": index_activity(ctx, index, by, since, quiet_for, limit, ctx.settings.search_timeout)}
