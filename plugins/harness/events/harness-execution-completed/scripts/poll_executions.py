# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from harness_base.events import poll

CONDITION = "completed"


def main(ctx, cursor="", filter=None):
    s = ctx.settings
    events, next_cursor = poll(
        ctx, CONDITION, cursor, filter or {}, s.projects, s.overlap_minutes, s.lookback_hours, s.max_pages
    )
    return {"events": events, "nextCursor": next_cursor}
