# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from bigpanda_base.incidents import list_incidents


def main(ctx, environment="", query="", folder="", since="", until="", sort_by="last_change", limit=20):
    return {"incidents": list_incidents(ctx, environment, query, folder, since, until, sort_by, limit)}
