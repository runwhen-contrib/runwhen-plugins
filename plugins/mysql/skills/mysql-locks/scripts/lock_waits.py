# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from mysql_locks.settings import read_settings
from mysql_locks.locks import lock_waits


def main(ctx):
    st = read_settings(ctx.settings)
    return {"lockWaits": lock_waits(ctx, st.max_items)}
