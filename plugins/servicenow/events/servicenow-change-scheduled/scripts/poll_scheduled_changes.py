# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from snow_ticket_ops.polls import poll_scheduled_changes


def main(ctx, cursor="", principal=""):
    events, next_cursor = poll_scheduled_changes(ctx, cursor, ctx.settings.max_pages, principal)
    return {"events": events, "nextCursor": next_cursor}
