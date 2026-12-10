# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from cbac_base.computers import list_computers


def main(ctx, connected="", policy="", name="", q=None, include_deleted=False, sort="name ASC", limit=100):
    return {"computers": list_computers(ctx, connected, policy, name, q or [], include_deleted, sort, limit)}
