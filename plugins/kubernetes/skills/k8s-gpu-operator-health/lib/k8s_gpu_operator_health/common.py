"""Small pure helpers shared by this skill's modules: bounds, time, conditions, selectors."""

import re
from datetime import datetime, timedelta, timezone

from k8s_gpu_operator_health.errors import RwError

NESTED_LIMIT = 50  # most entries in a list nested inside an output entry
TEXT_LIMIT = 1024  # most characters in a free-text field
_DURATION = re.compile(r"^\s*(\d+)\s*([smhd])\s*$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def cap(items, max_items):
    """Bound a top-level list output to max_items entries."""
    return list(items)[: int(max_items)]


def nested(items, limit=NESTED_LIMIT):
    """Bound a list nested inside an output entry."""
    return list(items)[:limit]


def trunc(text, limit=TEXT_LIMIT):
    """(text cut to `limit` characters, whether it was cut). None stays None."""
    if text is None:
        return None, False
    text = str(text)
    return (text[:limit], True) if len(text) > limit else (text, False)


def parse_time(value):
    """RFC 3339 string (as the Kubernetes API writes it) -> aware datetime, or None."""
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fmt_time(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse_duration(text, name="since", minimum=1, maximum=7 * 86400):
    """'90s', '15m', '1h', '2d' -> seconds; anything else (or out of range) is invalid_input."""
    m = _DURATION.match(str(text or ""))
    if not m:
        raise RwError("invalid_input", f"{name} must be a duration such as 30m, 1h or 2d, got {text!r}")
    seconds = int(m.group(1)) * _UNITS[m.group(2)]
    if not minimum <= seconds <= maximum:
        raise RwError(
            "invalid_input", f"{name} must be from {minimum}s to {maximum // 86400}d, got {text!r}"
        )
    return seconds


def setting_int(settings, name, low, high):
    """An integer setting within [low, high] (the platform may not enforce tasks.yaml bounds)."""
    value = getattr(settings, name)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RwError("invalid_input", f"setting {name} must be an integer from {low} to {high}, got {value!r}")
    return value


def ago(now, seconds):
    return now - timedelta(seconds=seconds)


# ---------------------------------------------------------- conditions ----


def condition_view(cond):
    """One status condition as plain facts; reason and message cut at 1024 characters."""
    message, cut = trunc(cond.get("message"))
    reason, reason_cut = trunc(cond.get("reason"))
    return {
        "type": cond.get("type"),
        "status": cond.get("status"),
        "reason": reason,
        "message": message,
        "truncated": cut or reason_cut,
        "lastTransitionTime": cond.get("lastTransitionTime"),
    }


def condition_of(obj, ctype):
    """The view of the condition of type `ctype` in obj.status.conditions, or None."""
    for cond in ((obj or {}).get("status") or {}).get("conditions") or []:
        if cond.get("type") == ctype:
            return condition_view(cond)
    return None


def conditions(obj):
    return nested(condition_view(c) for c in ((obj or {}).get("status") or {}).get("conditions") or [])


def is_true(view):
    """True / False for a condition view's status; None when absent or Unknown."""
    if view is None or view.get("status") not in ("True", "False"):
        return None
    return view["status"] == "True"


# ----------------------------------------------------------- selectors ----


def matches_selector(labels, selector):
    """A metav1.LabelSelector (matchLabels, matchExpressions) against a label map. An empty
    selector matches everything; None matches nothing."""
    if selector is None:
        return False
    labels = labels or {}
    for k, v in (selector.get("matchLabels") or {}).items():
        if labels.get(k) != v:
            return False
    for expr in selector.get("matchExpressions") or []:
        key, op, values = expr.get("key"), expr.get("operator"), expr.get("values") or []
        if op == "In" and labels.get(key) not in values:
            return False
        if op == "NotIn" and key in labels and labels[key] in values:
            return False
        if op == "Exists" and key not in labels:
            return False
        if op == "DoesNotExist" and key in labels:
            return False
    return True


# -------------------------------------------------------------- target ----

_PLURALS = {
    "connections": "kubernetes/connection",
    "namespaces": "kubernetes/namespace",
    "nodes": "kubernetes/node",
    "daemonsets": "kubernetes/daemonset",
    "statefulsets": "kubernetes/statefulset",
}


def target_type(ctx):
    """ctx.resource.type, else the type named by the plural segment of ctx.resource.path."""
    rtype = getattr(ctx.resource, "type", None)
    if rtype:
        return rtype
    segments = (getattr(ctx.resource, "path", None) or "").strip("/").split("/")
    return _PLURALS.get(segments[-2]) if len(segments) >= 2 else None


def target(ctx, skill, allowed):
    """(type, name) of the target: the connection ('kubernetes/connection', None), a namespace, a
    node, a DaemonSet or a StatefulSet. A type not in `allowed` is invalid_input."""
    rtype = target_type(ctx)
    if rtype in ("kubernetes", "kubernetes/connection"):
        rtype = "kubernetes/connection"
    if rtype not in allowed:
        raise RwError("invalid_input", f"{skill} does not apply to {rtype!r}")
    return rtype, (None if rtype == "kubernetes/connection" else ctx.resource.name)
