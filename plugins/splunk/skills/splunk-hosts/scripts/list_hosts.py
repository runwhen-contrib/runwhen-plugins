# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from splunk_base.hosts import list_hosts


def main(ctx, index="*", since="-7d", quiet_for="", name_contains="", limit=200):
    return {"hosts": list_hosts(ctx, index, since, quiet_for, name_contains, limit, ctx.settings.search_timeout)}
