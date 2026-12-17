"""Small pure helpers: times, bounds, SPL quoting. No I/O."""

import json
import re
from datetime import datetime, timezone

from .errors import RwError

# Splunk time modifiers: now, -24h, -7d@d, @w1, +1h, -1d@d+8h, an epoch time, 0 (all time).
_RELATIVE = re.compile(r"^(now|0|[+-]?\d+(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|week|weeks|mon|month|months|q|qtr|qtrs|quarter|quarters|y|yr|yrs|year|years)?(@[A-Za-z]+[0-9]?([+-]\d+[A-Za-z]+)?)?|@[A-Za-z]+[0-9]?([+-]\d+[A-Za-z]+)?)$")
_EPOCH = re.compile(r"^\d{9,11}(\.\d{1,6})?$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?)?$")
_DURATION = re.compile(r"^([1-9][0-9]*)(s|m|h|d|w)$")
_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def stamp(moment):
    """A datetime as RFC 3339 UTC with milliseconds and Z."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def epoch(moment):
    return moment.astimezone(timezone.utc).timestamp()


def iso_from_epoch(value):
    """Splunk's epoch seconds ("1797542345", 1797542345.25) as RFC 3339 UTC; None when missing or not a number."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return stamp(datetime.fromtimestamp(number, tz=timezone.utc))


def epoch_from(value):
    """Epoch seconds from Splunk's epoch strings or ISO times ("2026-12-17T21:19:13.286+00:00"); None if neither."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if not _ISO.match(text) and not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:\d{2}$", text):
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def splunk_time(value, name, default):
    """A time Splunk's earliest_time / latest_time accept. Relative modifiers (-24h, -7d@d, now) and epoch
    seconds pass through; an ISO 8601 time becomes epoch seconds (Splunk's own parser wants its time_format);
    a bare duration such as 24h is read as -24h. Real-time windows (rt) are refused: a task must finish."""
    text = str(value if value is not None else "").strip() or default
    if text.lower().startswith("rt"):
        raise RwError("invalid_input", f"{name}: real-time searches (rt...) are not supported; use a past window such as -15m")
    if _DURATION.match(text):
        return f"-{text}"
    if _RELATIVE.match(text) or _EPOCH.match(text):
        return text
    if _ISO.match(text):
        seconds = epoch_from(text)
        if seconds is not None:
            return str(int(seconds))
    raise RwError(
        "invalid_input",
        f"{name} must be a Splunk time modifier (now, -24h, -7d@d, @d), epoch seconds or an ISO 8601 time; got {text!r}",
    )


def duration_seconds(value, name):
    """A duration such as 15m, 2h, 1d as seconds; 0 for empty."""
    text = str(value or "").strip()
    if not text:
        return 0
    match = _DURATION.match(text)
    if not match:
        raise RwError("invalid_input", f"{name} must be a duration such as 30s, 15m, 2h or 1d; got {text!r}")
    return int(match.group(1)) * _SECONDS[match.group(2)]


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


def spl_string(value):
    """A value as an SPL double-quoted string: backslashes and quotes escaped."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


_FIELD_VALUE = re.compile(r"^[A-Za-z0-9_.:\-*]+$")


def spl_value(value):
    """A field value for SPL: as is when it is a plain token (letters, digits, _ . : - *), else quoted."""
    value = str(value)
    return value if _FIELD_VALUE.match(value) else spl_string(value)


def as_int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def split_list(value):
    """Splunk's comma-separated settings ("email,webhook") as a list."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def bound_rows(rows, max_bytes):
    """(rows, omitted): rows cut from the end so their JSON stays under max_bytes."""
    rows = list(rows)
    size = len(json.dumps(rows, separators=(",", ":")))
    omitted = 0
    while rows and size > max_bytes:
        drop = max(1, len(rows) // 4)
        rows = rows[:-drop]
        omitted += drop
        size = len(json.dumps(rows, separators=(",", ":")))
    return rows, omitted


# Fields Splunk adds to every event that say nothing about it: index internals (_bkt, _cd, _si, _serial, _indextime,
# _sourcetype), the date_* split of _time, and parser bookkeeping. _time and _raw stay.
_NOISE = {"linecount", "punct", "splunk_server", "splunk_server_group", "timeendpos", "timestartpos"}


def is_noise(field):
    field = str(field)
    if field in ("_time", "_raw"):
        return False
    return field.startswith("_") or field.startswith("date_") or field in _NOISE


def trim_fields(fields, rows):
    """(fields, rows) without Splunk's bookkeeping fields (is_noise)."""
    kept = [f for f in fields if not is_noise(f)]
    return kept, [{k: v for k, v in row.items() if not is_noise(k)} for row in rows]


SEVERITY = {1: "debug", 2: "info", 3: "low", 4: "medium", 5: "high", 6: "critical"}


def severity_label(value):
    return SEVERITY.get(as_int(value), "")
