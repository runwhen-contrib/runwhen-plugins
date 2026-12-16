"""Small pure helpers: times, durations, numbers and bounds. No I/O."""

import math
import re
from datetime import datetime, timezone

from .errors import RwError

UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0, "y": 31536000.0}
_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d|w|y)")
_DURATION = re.compile(r"^(?:\d+(?:\.\d+)?(?:ms|s|m|h|d|w|y))+$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?:Z|[+-]\d{2}:?\d{2})?$")


def text(value, name, required=True, limit=2000):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def clamp(value, low, high, name):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, number))


def duration(value, name):
    """Seconds from a Prometheus duration (`90s`, `5m`, `1h30m`, `2d`) or a number of seconds."""
    value = str(value or "").strip()
    if _NUMBER.match(value):
        return float(value)
    if not _DURATION.match(value):
        raise RwError("invalid_input", f"{name} must be a duration such as 30s, 5m, 1h30m or 2d, got {value!r}")
    return sum(float(n) * UNITS[u] for n, u in _PART.findall(value))


def epoch(moment):
    """An aware datetime as UTC seconds."""
    return moment.astimezone(timezone.utc).timestamp()


def parse_rfc3339(value):
    """UTC seconds from an RFC 3339 timestamp; Prometheus's nanoseconds are cut to microseconds."""
    value = str(value).strip().replace(" ", "T")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    match = re.match(r"^(.*T\d{2}:\d{2}:\d{2})\.(\d+)(.*)$", value)
    if match:
        value = f"{match.group(1)}.{match.group(2)[:6]}{match.group(3)}"
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def moment(value, now, name):
    """UTC seconds for a time input: empty or `now`; `now-1h`; a duration such as `1h` (read as
    now-1h); an RFC 3339 timestamp; or UTC seconds."""
    value = str(value or "").strip()
    if value in ("", "now"):
        return now
    if value.startswith("now-") and _DURATION.match(value[4:]):
        return now - duration(value[4:], name)
    if _DURATION.match(value):
        return now - duration(value, name)
    if _NUMBER.match(value):
        return float(value)
    if _RFC3339.match(value):
        try:
            return parse_rfc3339(value)
        except ValueError:
            pass
    raise RwError(
        "invalid_input",
        f"{name} must be now, now-<duration>, a duration like 1h (read as now-1h), an RFC 3339 timestamp or "
        f"UTC seconds; got {value!r}",
    )


def api_time(seconds):
    """A time parameter Prometheus accepts: UTC seconds with milliseconds."""
    return f"{seconds:.3f}"


def iso(seconds):
    """UTC seconds as RFC 3339 with milliseconds and Z; None for a missing time."""
    if seconds is None:
        return None
    moment_ = datetime.fromtimestamp(float(seconds), tz=timezone.utc)
    return moment_.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment_.microsecond // 1000:03d}Z"


def iso_text(value):
    """A Prometheus RFC 3339 timestamp normalized to iso(); the zero time and junk become None."""
    if not value or str(value).startswith("0001-01-01"):
        return None
    try:
        return iso(parse_rfc3339(value))
    except (ValueError, OverflowError):
        return None


def number(raw):
    """A sample value as a float, or None for NaN, +Inf, -Inf and anything that is not a number."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def sample(raw):
    """{value, raw?}: the value as a number, plus Prometheus's own text when it is not finite."""
    value = number(raw)
    out = {"value": value}
    if value is None and raw is not None:
        out["raw"] = str(raw)
    return out


def step_text(seconds):
    """A step Prometheus accepts, in seconds (`15s`, `0.5s`)."""
    return f"{int(seconds)}s" if float(seconds).is_integer() else f"{seconds:g}s"


def fmt_seconds(seconds):
    """A whole-number duration in Prometheus's notation (`1h30m`, `45s`)."""
    seconds = int(round(seconds))
    if seconds <= 0:
        return "0s"
    out = ""
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            out += f"{seconds // size}{unit}"
            seconds %= size
    return out
