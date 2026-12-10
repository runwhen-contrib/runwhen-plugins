"""Small pure helpers: times, lists, bounds. No I/O."""

import re
from datetime import datetime, timedelta, timezone

from .errors import RwError

_DURATION = re.compile(r"^([1-9][0-9]*)([mhdw])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}
_ISO = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?(Z|[+-]\d{2}:?\d{2})?$"
)


def stamp(moment):
    """A datetime as UTC RFC 3339 with milliseconds and Z, the form xMatters prints and accepts."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def parse_iso(text):
    """An xMatters timestamp (2026-12-10T05:44:23.000Z, ...+0000) as an aware datetime, or None."""
    text = str(text or "").strip()
    match = _ISO.match(text)
    if not match:
        return None
    year, month, day, hour, minute, second, frac, zone = match.groups()
    micro = int((frac or "0")[:6].ljust(6, "0"))
    try:
        moment = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0), micro)
    except ValueError:
        return None
    if zone in (None, "Z"):
        return moment.replace(tzinfo=timezone.utc)
    sign = 1 if zone[0] == "+" else -1
    digits = zone[1:].replace(":", "")
    offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return moment.replace(tzinfo=timezone(sign * offset))


def when(value, name, now):
    """A time input as an xMatters UTC timestamp: a duration back from now (`30m`, `24h`, `7d`,
    `2w`), `now`, or an ISO timestamp. Empty stays empty."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text == "now":
        return stamp(now)
    match = _DURATION.match(text)
    if match:
        return stamp(now - timedelta(**{_UNITS[match.group(2)]: int(match.group(1))}))
    moment = parse_iso(text)
    if moment is None:
        raise RwError(
            "invalid_input",
            f"{name} must be a duration such as 30m, 24h or 7d, `now`, or an ISO timestamp; got {text!r}",
        )
    return stamp(moment)


def split(value):
    """A comma-separated string or a list as a list of non-empty stripped strings."""
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def choices(value, allowed, name):
    """split() upper-cased, each value one of `allowed`."""
    out = [v.upper() for v in split(value)]
    for item in out:
        if item not in allowed:
            raise RwError("invalid_input", f"{name} must be one of {', '.join(allowed)}; got {item!r}")
    return out


def clamp(value, low, high, name):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, number))


def text(value, name, required=True, limit=1000):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def ref_name(ref):
    """A reference object's name: targetName for people and groups, name for forms and plans."""
    if not isinstance(ref, dict):
        return ""
    return str(ref.get("targetName") or ref.get("name") or "")


def full_name(ref):
    if not isinstance(ref, dict):
        return ""
    return " ".join(p for p in (str(ref.get("firstName") or ""), str(ref.get("lastName") or "")) if p)


def data_of(page):
    """The `data` list of an embedded pagination ({count, total, data}), or []."""
    if isinstance(page, dict) and isinstance(page.get("data"), list):
        return [d for d in page["data"] if isinstance(d, dict)]
    return []
