"""Small pure helpers: enforcement levels, times, App Control query values, bounds. No I/O."""

import re
from datetime import datetime, timezone

from .errors import RwError

# computer.enforcementLevel / policy.enforcementLevel (REST API v1 reference, computer and policy objects)
ENFORCEMENT = {
    20: "High (Block Unapproved)",
    30: "Medium (Prompt Unapproved)",
    35: "Local approval",
    40: "Low (Monitor Unapproved)",
    60: "None (Visibility)",
    80: "None (Disabled)",
}

_FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_CONDITION = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,63})([:!<>+\-])(.{0,1000})$", re.S)
_SORT = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,63})(\s+(ASC|DESC))?$", re.I)
_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$")


def enforcement(level):
    """The label of an enforcement level, e.g. 20 -> "High (Block Unapproved)"; None when unknown."""
    if isinstance(level, bool) or not isinstance(level, int):
        return None
    return ENFORCEMENT.get(level, f"Level {level}")


def stamp(moment):
    """A datetime as RFC 3339 UTC with milliseconds and Z."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def millis(moment):
    return int(moment.astimezone(timezone.utc).timestamp() * 1000)


def iso(value):
    """An App Control date/time (UTC, with or without fraction and Z) as RFC 3339 with
    milliseconds and Z, so two of them compare as strings; None for empty or unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    match = _TIME.match(value.strip())
    if not match:
        return None
    day, clock, fraction, zone = match.groups()
    try:
        moment = datetime.fromisoformat(f"{day}T{clock}{(fraction or '')[:7]}{_zone(zone)}")
    except ValueError:
        return None
    return stamp(moment)


def _zone(zone):
    if not zone or zone == "Z":
        return "+00:00"
    return zone if ":" in zone else f"{zone[:3]}:{zone[3:]}"


def escape(value):
    """A literal for an App Control q value: `\\`, `|` and `*` escaped (REST API v1 "Escaping")."""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("*", "\\*")


def pattern(value):
    """A user pattern for a q value: `*` stays a wildcard, `\\` and `|` are escaped."""
    return str(value).replace("\\", "\\\\").replace("|", "\\|")


def condition(text):
    """One raw q condition (`field<op>value`, op one of : ! < > + -), checked for shape only."""
    text = str(text or "").strip()
    if not _CONDITION.match(text):
        raise RwError(
            "invalid_input",
            f"{text!r} is not an App Control condition: field<op>value with op one of : ! < > + - "
            "(e.g. connected:false, daysOffline>7, policyName:Servers*)",
        )
    return text


def sort_spec(text, default):
    text = " ".join(str(text or "").split()) or default
    match = _SORT.match(text)
    if not match:
        raise RwError("invalid_input", f"sort must be <field> [ASC|DESC], got {text!r}")
    return f"{match.group(1)} {(match.group(3) or 'ASC').upper()}"


def split_name(name):
    """(domain, host) of an App Control computer name, "US-DC\\USAPP01" -> ("US-DC", "USAPP01")."""
    name = str(name or "")
    if "\\" in name:
        domain, host = name.rsplit("\\", 1)
        return domain, host
    return "", name


def name_conditions(value):
    """The q condition for a computer name or pattern. A name with a domain matches the whole
    name; one without matches the host part too (`usapp*` finds US-DC\\USAPP01), as
    `name:usapp*|*\\\\usapp*`."""
    value = str(value or "").strip()
    if not value:
        return None
    if "\\" in value:
        domain, host = value.rsplit("\\", 1)
        return f"name:{pattern(domain)}\\\\{pattern(host)}"
    return f"name:{pattern(value)}|*\\\\{pattern(value)}"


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


def tristate(value, name):
    """"" (either), True or False from an input that may be a boolean or a string."""
    if isinstance(value, bool):
        return value
    value = text(value, name, required=False).lower()
    if value in ("", "any", "all"):
        return ""
    if value in ("true", "yes", "connected"):
        return True
    if value in ("false", "no", "disconnected"):
        return False
    raise RwError("invalid_input", f"{name} must be true, false or empty, got {value!r}")


def is_id(value):
    return bool(re.fullmatch(r"[0-9]{1,10}", str(value or "").strip()))


def field_name(value, name):
    value = text(value, name)
    if not _FIELD.match(value):
        raise RwError("invalid_input", f"{name} {value!r} is not a field name")
    return value
