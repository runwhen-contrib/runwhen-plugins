# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from kafka_base.admin import group_lag


def main(ctx, group="", pod="", container="", bootstrap_server="localhost:9092"):
    return {"lag": group_lag(ctx, group, pod, container, bootstrap_server, ctx.settings.max_rows)}
