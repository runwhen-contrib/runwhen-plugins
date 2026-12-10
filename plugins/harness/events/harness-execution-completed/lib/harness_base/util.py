"""Small pure helpers: times, identifiers, bounds, lists. No I/O."""

import re
from datetime import datetime, timezone

from .errors import RwError

# Harness entity identifiers (project, pipeline, org): a letter or _, then letters, digits, _ and $.
IDENTIFIER = re.compile(r"^[A-Za-z_][0-9A-Za-z_$]{0,127}$")
# A plan execution id: Harness' 22-character base64url uuid (any id of these characters is accepted).
EXECUTION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DURATION = re.compile(r"^([1-9][0-9]*)([mhdw])$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?)?$")
_MILLIS = re.compile(r"^[0-9]{12,14}$")
_UNIT_MS = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}


def iso(ms):
    """UTC milliseconds as RFC 3339 with milliseconds and Z; None for a missing or zero time."""
    if ms is None or isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
        return None
    moment = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def millis(moment):
    """A datetime as UTC milliseconds."""
    return int(moment.astimezone(timezone.utc).timestamp() * 1000)


def stamp(moment):
    return iso(millis(moment))


def to_millis(value, name, now_ms):
    """A time input as UTC milliseconds: a duration back from now (`30m`, `24h`, `7d`, `2w`), an ISO
    date or timestamp (UTC unless it says otherwise), or epoch milliseconds. Empty is None."""
    text = str(value or "").strip()
    if not text:
        return None
    match = _DURATION.match(text)
    if match:
        return now_ms - int(match.group(1)) * _UNIT_MS[match.group(2)]
    if text.startswith("now-") and _DURATION.match(text[4:]):
        return to_millis(text[4:], name, now_ms)
    if text == "now":
        return now_ms
    if _MILLIS.match(text):
        return int(text)
    if _ISO.match(text):
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return millis(parsed)
    raise RwError(
        "invalid_input",
        f"{name} must be a duration like 30m, 24h or 7d, an ISO timestamp or epoch milliseconds; got {text!r}",
    )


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


def split(value):
    """A comma-separated string or a list as a list of non-empty strings, order kept, no repeats."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    out = []
    for item in items:
        item = str(item).strip()
        if item and item not in out:
            out.append(item)
    return out


def identifier(value, name):
    value = text(value, name, limit=128)
    if not IDENTIFIER.match(value):
        raise RwError(
            "invalid_input",
            f"{name} must be a Harness identifier (a letter or _, then letters, digits, _ or $); got {value!r}",
        )
    return value


def identifiers(value, name):
    return [identifier(v, name) for v in split(value)]


def execution_id(value, name="planExecutionId"):
    value = text(value, name, limit=64)
    if not EXECUTION_ID.match(value):
        raise RwError("invalid_input", f"{name} must be a Harness plan execution id; got {value!r}")
    return value


def tag_strings(tags):
    """Harness tags as `key:value` (or `key`), from a list of {key, value} or a {key: value} map."""
    pairs = []
    if isinstance(tags, dict):
        pairs = list(tags.items())
    elif isinstance(tags, list):
        pairs = [(t.get("key"), t.get("value")) for t in tags if isinstance(t, dict)]
    out = []
    for key, value in pairs:
        if not key:
            continue
        shown = f"{key}:{value}" if value not in (None, "") else str(key)
        if shown not in out:
            out.append(shown)
    return out


def tag_labels(tags):
    """Harness tags as resource labels: key -> value ("" for a key-only tag)."""
    out = {}
    pairs = tags.items() if isinstance(tags, dict) else [
        (t.get("key"), t.get("value")) for t in tags or [] if isinstance(t, dict)
    ]
    for key, value in pairs:
        if key:
            out.setdefault(str(key), "" if value is None else str(value))
    return out


def seconds_between(start_ms, end_ms):
    if not isinstance(start_ms, (int, float)) or not isinstance(end_ms, (int, float)) or end_ms < start_ms:
        return None
    return int(round((end_ms - start_ms) / 1000.0))
