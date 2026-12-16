"""Small pure helpers: times, GUIDs, bounds, severities. No I/O."""

import re
from datetime import datetime, timedelta, timezone

from .errors import RwError

# UFM's severities, lowest first (alarms and events; ports and systems use Info..Critical too).
SEVERITIES = ("Info", "Warning", "Minor", "Major", "Critical")
_UFM_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$")
_DURATION = re.compile(r"^([1-9][0-9]*)(s|sec|m|min|h|d)$")
_RELATIVE = re.compile(r"^-([0-9]+)(s|sec|m|min|h|d)$")
_HEX_GUID = re.compile(r"^(0x)?[0-9a-fA-F]{16}$")
_UNITS = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "d": 86400}


def stamp(moment):
    """A datetime as RFC 3339 UTC with seconds and Z."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ufm_time(value):
    """A UFM timestamp ("2026-12-14 03:00:14", the server's clock, read as UTC), an ISO time or epoch
    seconds/milliseconds, as RFC 3339 UTC; None when missing or not a time."""
    if value is None or value == "" or value == "N/A":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000.0 if value > 10**11 else float(value)
        return stamp(datetime.fromtimestamp(seconds, tz=timezone.utc))
    text = str(value).strip()
    match = _UFM_TS.match(text)
    if not match:
        return None
    zone = match.group(4) or "Z"
    try:
        moment = datetime.fromisoformat(f"{match.group(1)}T{match.group(2)}{'+00:00' if zone == 'Z' else zone}")
    except ValueError:
        return None
    return stamp(moment)


def since_cutoff(value, now, name="since"):
    """The RFC 3339 cutoff for a `since` input: a duration (`2h`, `30m`, `1d`), `-2h` (UFM's own
    relative form), or an ISO time. Empty is no cutoff (None)."""
    text = str(value or "").strip()
    if not text:
        return None
    match = _DURATION.match(text) or _RELATIVE.match(text)
    if match:
        return stamp(now - timedelta(seconds=int(match.group(1)) * _UNITS[match.group(2)]))
    iso = ufm_time(text)
    if iso:
        return iso
    raise RwError("invalid_input", f"{name} must be a duration like 2h, 30m or 1d, or an ISO time; got {text!r}")


def relative_time(value, name, default):
    """A UFM telemetry start/end time: -<n><s|min|h|d> (UFM's form; `2h` is read as -2h), or an ISO
    time, passed through. Empty gives `default`."""
    text = str(value or "").strip() or default
    match = _DURATION.match(text)
    if match:
        unit = match.group(2)
        return f"-{match.group(1)}{'min' if unit in ('m', 'min') else unit}"
    match = _RELATIVE.match(text)
    if match:
        unit = match.group(2)
        return f"-{match.group(1)}{'min' if unit in ('m', 'min') else unit}"
    if ufm_time(text):
        return text
    raise RwError("invalid_input", f"{name} must be like -1h, -30min, 2h or an ISO time; got {text!r}")


def bare_guid(value):
    """A GUID as UFM names things: lowercase hex, no 0x."""
    text = str(value or "").strip().lower()
    return text[2:] if text.startswith("0x") else text


def is_guid(value):
    return bool(_HEX_GUID.match(str(value or "").strip()))


def clamp(value, low, high, name):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, number))


def text(value, name, required=True, limit=256):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def severity(value, name="severity"):
    """A UFM severity, case-insensitive, as UFM spells it; "" for empty."""
    text_value = str(value or "").strip()
    if not text_value:
        return ""
    for sev in SEVERITIES:
        if sev.lower() == text_value.lower():
            return sev
    raise RwError("invalid_input", f"{name} must be one of {', '.join(SEVERITIES)}; got {text_value!r}")


def severity_rank(value):
    """Order of a severity (unknown and N/A lowest)."""
    for i, sev in enumerate(SEVERITIES):
        if str(value or "").lower() == sev.lower():
            return i + 1
    return 0


def at_least(value, floor):
    """True when severity `value` is `floor` or worse (always true for an empty floor)."""
    return not floor or severity_rank(value) >= severity_rank(floor)


def count_by(rows, key):
    out = {}
    for row in rows:
        value = row.get(key)
        value = "" if value is None else str(value)
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def na(value):
    """UFM writes "N/A" (and "") for a value it does not have: None."""
    if value is None:
        return None
    if isinstance(value, str) and value.strip() in ("", "N/A", "n/a"):
        return None
    return value


def as_int(value):
    value = na(value)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def bounded(rows, limit):
    """{total, omitted, items} for a list cut to `limit`."""
    return {"total": len(rows), "omitted": max(len(rows) - limit, 0), "items": rows[:limit]}


def system_of_path(path):
    """The system name in a UFM object path: "Switch: sw-ufm-qm01 / 33" -> sw-ufm-qm01,
    "osl1-r07-ibl01 / 8" -> osl1-r07-ibl01, "default(2) / Computer: r-ufm77 / HCA-1/1" -> r-ufm77.
    None for Grid and site-level objects."""
    parts = [p.strip() for p in str(path or "").split(" / ")]
    for part in parts:
        match = re.match(r"^(Switch|Computer|Host|Gateway|Router|Device):\s*(.+)$", part)
        if match:
            return match.group(2).strip() or None
    first = parts[0] if parts else ""
    if not first or first in ("Grid",) or re.match(r"^[^ ]+\(\d+\)$", first) or first == "default":
        return None
    if len(parts) >= 2:
        return first
    return None
