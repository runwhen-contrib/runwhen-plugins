# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from alertmanager_base.alerts import list_groups


def main(ctx, filter="", receiver="", active=True, silenced=True, inhibited=True):  # noqa: A002
    s = ctx.settings
    return {"groups": list_groups(ctx, filter, receiver, active, silenced, inhibited, s.max_items, s.max_per_group)}
