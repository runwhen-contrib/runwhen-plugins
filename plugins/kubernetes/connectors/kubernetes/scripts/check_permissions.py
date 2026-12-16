# rw-compat: runtimes with SDK < 0.8 only put skills/<skill>/lib on sys.path; add this item's own lib/.
import pathlib as _rw_pathlib, sys as _rw_sys
_rw_lib = str(_rw_pathlib.Path(__file__).resolve().parents[1] / "lib")
if _rw_lib not in _rw_sys.path:
    _rw_sys.path.append(_rw_lib)
# end rw-compat

from k8s_base.errors import RwError
from k8s_base.permissions import check


def _bounded(settings, name, low, high):
    value = getattr(settings, name)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RwError("invalid_input", f"setting {name} must be an integer from {low} to {high}")
    return value


def main(ctx, rules, namespaces=(), namespaces_truncated=False):
    max_reviews = _bounded(ctx.settings, "max_reviews", 1, 20000)
    max_namespaces = _bounded(ctx.settings, "max_namespaces", 1, 5000)
    return {
        "access": check(
            ctx, list(rules), list(namespaces), max_reviews, max_namespaces,
            namespaces_truncated=namespaces_truncated,
        ),
    }
