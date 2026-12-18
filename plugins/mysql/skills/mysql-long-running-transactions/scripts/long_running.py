# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from mysql_long_running.settings import read_settings
from mysql_long_running.long_running import long_running
from mysql_long_running.db import parse_duration


def main(ctx, min_duration="60s"):
    st = read_settings(ctx.settings)
    seconds = int(parse_duration(min_duration, "minDuration")) if str(min_duration).strip() not in ("0", "0s") else 0
    return {"longRunning": long_running(ctx, seconds, st.max_items)}
