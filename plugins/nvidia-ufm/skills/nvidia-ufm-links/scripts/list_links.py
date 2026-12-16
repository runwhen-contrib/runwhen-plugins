# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from nvidia_ufm_base.links import list_links


def main(ctx, system="", problems_only=False, include_cable=False):
    return {"links": list_links(ctx, system, problems_only, include_cable, ctx.settings.max_items)}
