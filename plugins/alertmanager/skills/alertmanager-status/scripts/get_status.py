# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

import os

from alertmanager_base.errors import RwError
from alertmanager_base.status import get_status


def main(ctx):
    status, config = get_status(ctx)
    # an artifact output is a file under $RW_OUT; the script returns no value for it
    out_dir = os.environ.get("RW_OUT")
    if not out_dir:
        raise RwError("internal", "RW_OUT is not set: nowhere to write the config artifact")
    with open(os.path.join(out_dir, "config.yaml"), "w", encoding="utf-8") as out:
        out.write(config)
    return {"server": status}
