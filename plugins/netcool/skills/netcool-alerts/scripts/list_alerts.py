# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from netcool_base.alerts import DEFAULT_ORDER, list_alerts


def main(ctx, node="", min_severity="1", alert_group="", manager="", location="", summary="", acknowledged="",
         since="", filter="", order_by=DEFAULT_ORDER, limit=50):
    return {
        "alerts": list_alerts(
            ctx, node, min_severity, alert_group, manager, location, summary, acknowledged, since, filter,
            order_by, limit
        )
    }
