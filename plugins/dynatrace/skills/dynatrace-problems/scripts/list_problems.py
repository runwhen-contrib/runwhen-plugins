# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from dynatrace_base.problems import list_problems


def main(ctx, status="", severity="", impact="", management_zone="", entity_selector="", text="", since="now-24h", until="", limit=50):
    return {
        "problems": list_problems(
            ctx, status, severity, impact, management_zone, entity_selector, text, since, until, limit
        )
    }
