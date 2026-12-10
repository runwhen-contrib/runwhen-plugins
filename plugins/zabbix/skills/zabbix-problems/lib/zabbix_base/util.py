"""Small pure helpers: times, severities, tags, input checks. No I/O.

Zabbix speaks Unix seconds and strings: every id and number in an answer is a string, and a time
is seconds since the epoch ("0" for "never"). Tasks return ISO 8601 times and real numbers.
"""

import re
from datetime import datetime, timezone

from .errors import RwError

# Trigger and problem severities, by number (Zabbix: Administration > General > Trigger severities).
SEVERITIES = ("Not classified", "Information", "Warning", "Average", "High", "Disaster")
_SEVERITY_ALIASES = {
    "not classified": 0, "notclassified": 0, "not_classified": 0, "unclassified": 0,
    "information": 1, "info": 1,
    "warning": 2, "warn": 2,
    "average": 3,
    "high": 4,
    "disaster": 5,
}
VALUE_TYPES = {"0": "float", "1": "character", "2": "log", "3": "unsigned", "4": "text", "5": "binary"}
NUMERIC_VALUE_TYPES = ("0", "3")
INTERFACE_TYPES = {"1": "agent", "2": "snmp", "3": "ipmi", "4": "jmx"}
AVAILABILITY = {"0": "unknown", "1": "available", "2": "unavailable"}

_DURATION = re.compile(r"^([1-9][0-9]*)([smhdw])$")
_RELATIVE = re.compile(r"^now(?:-([1-9][0-9]*)([smhdw]))?$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?)?$")
_SECONDS = re.compile(r"^[0-9]{9,10}$")
_MILLIS = re.compile(r"^[0-9]{13}$")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_PERIOD = re.compile(r"^([0-9]+)([smhdw]?)$")


def iso(seconds):
    """Unix seconds (int or Zabbix's string) as RFC 3339 UTC with Z; None for 0, "" or missing."""
    try:
        value = int(str(seconds))
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(moment):
    """A datetime as Unix seconds."""
    return int(moment.astimezone(timezone.utc).timestamp())


def stamp(moment):
    """A datetime as RFC 3339 UTC with milliseconds."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def when(value, name, now_s):
    """Unix seconds for a time input, or None when empty. Accepts `now`, `now-2h`, a duration such
    as `24h` (read as now-24h; units s, m, h, d, w), an ISO 8601 time, Unix seconds or
    milliseconds."""
    text_value = str(value if value is not None else "").strip()
    if not text_value:
        return None
    match = _DURATION.match(text_value)
    if match:
        return now_s - int(match.group(1)) * _UNIT[match.group(2)]
    match = _RELATIVE.match(text_value)
    if match:
        if not match.group(1):
            return now_s
        return now_s - int(match.group(1)) * _UNIT[match.group(2)]
    if _SECONDS.match(text_value):
        return int(text_value)
    if _MILLIS.match(text_value):
        return int(text_value) // 1000
    if _ISO.match(text_value):
        try:
            moment = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
        except ValueError:
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return epoch(moment)
    raise RwError(
        "invalid_input",
        f"{name} must be now, now-<n><s|m|h|d|w>, a duration like 24h, an ISO 8601 time or Unix "
        f"seconds; got {text_value!r}",
    )


def period_seconds(value):
    """A Zabbix storage period ("7d", "365d", "3600") in seconds, or None for a macro or "0"."""
    match = _PERIOD.match(str(value or "").strip())
    if not match:
        return None
    seconds = int(match.group(1)) * _UNIT.get(match.group(2) or "s", 1)
    return seconds or None


def severity_name(value):
    try:
        return SEVERITIES[int(str(value))]
    except (ValueError, IndexError):
        return str(value)


def severities(value, name="severity"):
    """Severity numbers (0-5) from names (Disaster, High, ...) or numbers, comma-separated or a list."""
    out = []
    for item in split(value):
        key = item.strip().lower()
        if key.isdigit() and 0 <= int(key) <= 5:
            number = int(key)
        elif key in _SEVERITY_ALIASES:
            number = _SEVERITY_ALIASES[key]
        else:
            raise RwError(
                "invalid_input",
                f"{name} must be severity names ({', '.join(SEVERITIES)}) or numbers 0-5; got {item!r}",
            )
        if number not in out:
            out.append(number)
    return out


def at_least(value, name="minSeverity"):
    """Severity numbers from `value` up to Disaster; [] when empty."""
    found = severities(value, name)
    if not found:
        return []
    if len(found) > 1:
        raise RwError("invalid_input", f"{name} takes one severity, got {value!r}")
    return list(range(found[0], 6))


def split(value):
    """A comma-separated string or a list as a list of non-empty stripped strings."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = str(value).split(",")
    return [str(v).strip() for v in items if str(v).strip()]


def tag_filters(value, name="tag"):
    """problem.get/event.get/host.get `tags` from "tag:value" strings: equals when a value is
    given, exists when only a tag name is."""
    out = []
    for item in split(value):
        tag, sep, tag_value = item.partition(":")
        tag = tag.strip()
        if not tag:
            raise RwError("invalid_input", f"{name} must be tag or tag:value, got {item!r}")
        if sep:
            out.append({"tag": tag, "value": tag_value.strip(), "operator": 1})
        else:
            out.append({"tag": tag, "operator": 4})
    return out


def tag_list(tags):
    """[{tag, value}] from Zabbix's tag objects."""
    out = []
    for tag in tags or []:
        if isinstance(tag, dict) and tag.get("tag"):
            out.append({"tag": str(tag["tag"]), "value": str(tag.get("value") or "")})
    return out


def tag_strings(tags):
    """Tags as Zabbix shows them: `tag:value`, or `tag` when the value is empty."""
    out = []
    for tag in tag_list(tags):
        shown = f"{tag['tag']}:{tag['value']}" if tag["value"] else tag["tag"]
        if shown not in out:
            out.append(shown)
    return out


def number(value):
    """A Zabbix numeric string as int or float; None when it is not a number."""
    text_value = str(value if value is not None else "").strip()
    try:
        return int(text_value)
    except ValueError:
        pass
    try:
        return float(text_value)
    except ValueError:
        return None


def flag(value):
    """Zabbix's "0"/"1" (or a bool) as a bool."""
    return str(value).strip().lower() in ("1", "true")


def ids(values):
    return [str(v) for v in values]


def clamp(value, low, high, name):
    try:
        count = int(value)
    except (TypeError, ValueError):
        raise RwError("invalid_input", f"{name} must be an integer, got {value!r}") from None
    return max(low, min(high, count))


def text(value, name, required=True, limit=2000):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise RwError("invalid_input", f"{name} is required")
    if len(value) > limit:
        raise RwError("invalid_input", f"{name} is longer than {limit} characters")
    return value


def boolean(value, name):
    """True, False or None (empty) from a boolean or "true"/"false"/"yes"/"no"/"1"/"0"/""."""
    if isinstance(value, bool):
        return value
    text_value = str(value if value is not None else "").strip().lower()
    if text_value == "":
        return None
    if text_value in ("true", "yes", "1"):
        return True
    if text_value in ("false", "no", "0"):
        return False
    raise RwError("invalid_input", f"{name} must be true, false or empty; got {value!r}")


def is_id(value):
    return bool(re.fullmatch(r"[0-9]{1,20}", str(value or "").strip()))
