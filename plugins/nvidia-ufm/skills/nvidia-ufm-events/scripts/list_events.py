# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from nvidia_ufm_base.events import list_events


def main(ctx, severity="", min_severity="", object_name="", object_type="", category="", since="24h"):
    return {
        "events": list_events(
            ctx, severity, min_severity, object_name, object_type, category, since, ctx.settings.max_items
        )
    }
