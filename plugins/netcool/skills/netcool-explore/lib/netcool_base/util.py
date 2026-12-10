"""Small pure helpers: ObjectServer SQL literals, severity and type names, times, bounds. No I/O."""

import re
from datetime import datetime, timezone

from .errors import RwError

# alerts.status Severity (IBM's alerts.status reference): also the event list colour.
SEVERITIES = {0: "Clear", 1: "Indeterminate", 2: "Warning", 3: "Minor", 4: "Major", 5: "Critical"}
SEVERITY_BY_NAME = {name.lower(): number for number, name in SEVERITIES.items()}
# alerts.status Type (IBM's reference, plus the ITM types IBM Tivoli Monitoring events carry).
TYPES = {
    0: "Type not set",
    1: "Problem",
    2: "Resolution",
    3: "Visionary problem",
    4: "Visionary resolution",
    7: "ISMs new alarm",
    8: "ISMs old alarm",
    11: "More Severe",
    12: "Less Severe",
    13: "Information",
    20: "ITMProblem",
    21: "ITMResolution",
}
# Rows that only clear their problem row (GenericClear pairs them); never an alert of their own.
RESOLUTION_TYPES = (2, 21)

_DURATION = re.compile(r"^([1-9][0-9]*)\s*([smhd])$")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_NVP = re.compile(r'\s*([A-Za-z_][A-Za-z0-9_.\-]*)="((?:[^"\\]|\\.)*)"\s*;?')


def severity_name(value):
    try:
        return SEVERITIES.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value or "")


def type_name(value):
    try:
        return TYPES.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value or "")


def severity(value, name):
    """A Severity from 0-5 or a name (critical, major, ...); RwError(invalid_input) otherwise."""
    text = str(value).strip().lower()
    if text in SEVERITY_BY_NAME:
        return SEVERITY_BY_NAME[text]
    try:
        number = int(text)
    except ValueError:
        raise RwError(
            "invalid_input", f"{name} must be 0-5 or a severity name (clear, indeterminate, warning, minor, "
            f"major, critical); got {value!r}"
        ) from None
    if number not in SEVERITIES:
        raise RwError("invalid_input", f"{name} must be between 0 (Clear) and 5 (Critical); got {number}")
    return number


def as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def iso(epoch):
    """ObjectServer `utc` (epoch seconds) as RFC 3339 with Z; None for a missing or zero time."""
    seconds = as_int(epoch, 0)
    if seconds <= 0:
        return None
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(moment):
    return int(moment.astimezone(timezone.utc).timestamp())


def stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def duration(value, name):
    """Seconds from `90s`, `30m`, `2h` or `1d`; 0 for empty."""
    text = str(value or "").strip().lower()
    if not text:
        return 0
    match = _DURATION.match(text)
    if not match:
        raise RwError("invalid_input", f"{name} must be a duration like 30m, 2h or 1d; got {value!r}")
    return int(match.group(1)) * _UNIT[match.group(2)]


def quote(value):
    """An ObjectServer SQL string literal: single quotes, a quote doubled. Control characters are refused."""
    text = str(value)
    if any(ord(c) < 32 for c in text):
        raise RwError("invalid_input", f"a value may not contain control characters: {text[:40]!r}")
    return "'" + text.replace("'", "''") + "'"


def split(value):
    """A comma-separated string or a list as a list of non-empty stripped strings."""
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def in_list(column, values):
    """`Column IN ('a','b')` (or `Column = 'a'`), "" when there are no values."""
    values = [v for v in values if str(v).strip()]
    if not values:
        return ""
    if len(values) == 1:
        return f"{column} = {quote(values[0])}"
    return f"{column} IN ({', '.join(quote(v) for v in values)})"


def conjoin(*clauses):
    """WHERE clauses ANDed, each in parentheses; empty ones left out."""
    clauses = [c for c in clauses if c]
    if len(clauses) == 1:
        return clauses[0]
    return " AND ".join(f"({c})" for c in clauses)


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


def nvp(extended):
    """ExtendedAttr's name-value pairs (`a="1";b="x"`, the nvp_* functions' format) as a dict."""
    out = {}
    for name, value in _NVP.findall(str(extended or "")):
        out[name] = re.sub(r"\\(.)", r"\1", value)
    return out


def column_order(columns):
    """ORDER BY text from [(column, descending)]."""
    return ", ".join(f"{c} {'DESC' if d else 'ASC'}" for c, d in columns)


_ORDER = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)(\s+(asc|desc))?\s*$", re.I)


def orderby(value, name="orderBy"):
    """Validated `Col [ASC|DESC], ...`, normalized."""
    parts = []
    for part in str(value or "").split(","):
        if not part.strip():
            continue
        match = _ORDER.match(part)
        if not match:
            raise RwError("invalid_input", f"{name} must be `Column [ASC|DESC], ...`; got {part.strip()!r}")
        parts.append(f"{match.group(1)} {(match.group(3) or 'ASC').upper()}")
    return ", ".join(parts)


def collist(value, name="collist"):
    cols = split(value)
    for col in cols:
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", col):
            raise RwError("invalid_input", f"{name}: {col!r} is not a column name")
    return cols
