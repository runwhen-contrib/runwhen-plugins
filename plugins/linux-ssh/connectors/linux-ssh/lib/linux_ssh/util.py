"""Small pure helpers: durations, numbers, text bounds, settings. No I/O."""

import re
from datetime import timezone

from .errors import RwError

MESSAGE_LIMIT = 1024
_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
_NA = {"", "n/a", "[n/a]", "[not supported]", "not supported", "[unknown error]", "[gpu is lost]",
       "[insufficient permissions]", "[requires reset]", "none", "[]"}


def parse_duration(value, name="duration", allow_zero=False):
    """Seconds from a duration such as `500ms`, `30s`, `1m30s`, `24h`; a bad value raises invalid_input."""
    text = str(value).strip().lower()
    if allow_zero and text in ("", "0"):
        return 0.0
    parts = _DURATION.findall(text)
    if not text or "".join(n + u for n, u in parts) != text:
        raise RwError("invalid_input", f"{name} must be a duration such as 30s, 10m or 24h, got {value!r}")
    seconds = sum(float(n) * _UNITS[u] for n, u in parts)
    if seconds <= 0 and not allow_zero:
        raise RwError("invalid_input", f"{name} must be greater than zero, got {value!r}")
    return seconds


def setting(settings, name, default):
    """A task setting by its snake_case name, or the default when the task does not declare it."""
    if settings is None:
        return default
    try:
        value = getattr(settings, name)
    except (AttributeError, KeyError):
        return default
    return default if value is None else value


def int_setting(settings, name, default, low, high):
    value = setting(settings, name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        camel = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)
        raise RwError("invalid_input", f"setting {camel} must be an integer from {low} to {high}")
    return value


def num_setting(settings, name, default, low, high):
    value = setting(settings, name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        camel = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)
        raise RwError("invalid_input", f"setting {camel} must be a number from {low} to {high}")
    return float(value)


def bool_setting(settings, name, default):
    value = setting(settings, name, default)
    if not isinstance(value, bool):
        camel = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)
        raise RwError("invalid_input", f"setting {camel} must be true or false")
    return value


def timeouts(settings):
    """(connect seconds as an int for ssh, command seconds) from connectTimeout and commandTimeout."""
    connect = parse_duration(setting(settings, "connect_timeout", "10s"), "connectTimeout")
    command = parse_duration(setting(settings, "command_timeout", "60s"), "commandTimeout")
    return min(max(int(round(connect)), 1), 3600), command


def clip(text, limit=MESSAGE_LIMIT):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def na(value):
    """None for nvidia-smi's and OVS's not-available spellings, else the stripped text."""
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _NA else text


def to_int(value):
    text = na(value)
    if text is None:
        return None
    try:
        return int(text, 0) if text.lower().startswith("0x") else int(float(text))
    except ValueError:
        return None


def to_float(value):
    text = na(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def stamp(moment):
    """A datetime as RFC 3339 UTC with seconds and Z."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bounded(items, limit):
    """{total, omitted, items} with at most `limit` items."""
    items = list(items)
    return {"total": len(items), "omitted": max(len(items) - limit, 0), "items": items[:limit]}
