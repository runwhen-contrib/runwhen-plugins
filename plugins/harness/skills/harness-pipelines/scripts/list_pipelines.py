# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from harness_base.pipelines import list_pipelines
from harness_base.projects import for_task


def main(ctx, project="", search="", limit=100):
    return {"pipelines": list_pipelines(ctx, for_task(ctx, project), search, limit)}
