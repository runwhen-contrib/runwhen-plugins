# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from alertmanager_base.alerts import list_alerts


def main(ctx, filter="", receiver="", active=True, silenced=True, inhibited=True, unprocessed=True):  # noqa: A002
    s = ctx.settings
    return {"alerts": list_alerts(ctx, filter, receiver, active, silenced, inhibited, unprocessed, s.max_items)}
