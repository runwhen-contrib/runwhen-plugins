# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from harness_base.executions import list_executions
from harness_base.projects import for_task


def main(ctx, project="", pipeline="", status="", since="7d", until="", search="", limit=20):
    scope = for_task(ctx, project)
    return {"executions": list_executions(ctx, scope, pipeline, status, since, until, search, limit)}
