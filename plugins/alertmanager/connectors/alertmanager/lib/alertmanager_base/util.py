"""Small pure helpers: times, matchers and bounds. No I/O."""

import re
from datetime import datetime, timezone

from .errors import RwError

_MATCHER = re.compile(
    r'\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*(=~|!~|!=|=)\s*(?:"((?:[^"\\]|\\.)*)"|([^,"{}\s]*))\s*(?:,|$)'
)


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


def epoch(moment):
    """An aware datetime as UTC seconds."""
    return moment.astimezone(timezone.utc).timestamp()


def parse_rfc3339(value):
    """UTC seconds from an RFC 3339 timestamp; nanoseconds are cut to microseconds."""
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


def iso(seconds):
    """UTC seconds as RFC 3339 with milliseconds and Z; None for a missing time."""
    if seconds is None:
        return None
    moment = datetime.fromtimestamp(float(seconds), tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def iso_text(value):
    """An Alertmanager timestamp normalized to iso() (milliseconds, Z); the zero time and junk become None."""
    if not value or str(value).startswith("0001-01-01"):
        return None
    try:
        return iso(parse_rfc3339(value))
    except (ValueError, OverflowError):
        return None


def matchers(value, name="filter"):
    """Alertmanager matcher strings (`alertname="X"`, `severity=~"crit.*"`) from a selector the way
    Prometheus writes one: `{a="b", c=~"d"}` or `a="b",c=~"d"`, or a list of single matchers. Each
    becomes one `filter` query parameter, which Alertmanager ANDs."""
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value if str(v).strip()]
        value = ",".join(parts)
    value = text(value, name, required=False, limit=4000).strip()
    if value.startswith("{") and value.endswith("}"):
        value = value[1:-1].strip()
    out, pos = [], 0
    while pos < len(value):
        match = _MATCHER.match(value, pos)
        if not match or match.end() == pos:
            raise RwError(
                "invalid_input",
                f'{name} must be matchers such as alertname="GPUXidError", severity=~"critical|warning"; '
                f"could not read {value[pos:pos + 40]!r}",
            )
        label, op, quoted, bare = match.groups()
        v = quoted if quoted is not None else bare
        out.append(f'{label}{op}"{v}"')
        pos = match.end()
    return out
