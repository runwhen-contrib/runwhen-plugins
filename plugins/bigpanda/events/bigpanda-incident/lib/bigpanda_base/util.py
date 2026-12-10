"""Small pure helpers: times, BPQL quoting, bounds. No I/O."""

import re
from datetime import datetime, timedelta, timezone

from .errors import RwError

_DURATION = re.compile(r"^([1-9][0-9]*)([smhdw])$")
_EPOCH = re.compile(r"^[0-9]{9,11}$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def iso(seconds):
    """Epoch seconds as RFC 3339 UTC with Z; None for a missing or non-numeric time."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds <= 0:
        return None
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(moment):
    """A datetime as epoch seconds."""
    return int(moment.astimezone(timezone.utc).timestamp())


def stamp(moment):
    return iso(epoch(moment))


def when(value, name, now):
    """Epoch seconds from `now-24h`, a duration such as `24h` (read as that long before now), an ISO
    timestamp, or epoch seconds. Empty gives None."""
    text_value = str(value or "").strip()
    if not text_value:
        return None
    if text_value.startswith("now-"):
        text_value = text_value[4:]
    if text_value == "now":
        return epoch(now)
    match = _DURATION.match(text_value)
    if match:
        return epoch(now - timedelta(seconds=int(match.group(1)) * _UNITS[match.group(2)]))
    if _EPOCH.match(text_value):
        return int(text_value)
    try:
        moment = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
    except ValueError:
        raise RwError(
            "invalid_input",
            f"{name} must be a duration like 24h (or now-24h), an ISO timestamp or epoch seconds; got {text_value!r}",
        ) from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return epoch(moment)


def clamp(value, low, high, name):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, number))


def text(value, name, required=True, limit=2000):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def bpql_value(value):
    """A BPQL value in double quotes, with `\\` and `"` escaped."""
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def bpql_in(field, values):
    """`field IN ["a", "b"]`, or "" when there are no values."""
    values = [str(v) for v in values or [] if str(v).strip()]
    if not values:
        return ""
    return f"{field} IN [{', '.join(bpql_value(v) for v in values)}]"


def bpql_and(*parts):
    """BPQL clauses joined with AND, each in parentheses when there is more than one; empty ones left out."""
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return parts[0] if parts else ""
    return " AND ".join(f"({p})" for p in parts)


def split(value):
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]
