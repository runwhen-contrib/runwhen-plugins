"""Bounded text and small value helpers."""

TEXT_LIMIT = 1024


def cut(value, limit=TEXT_LIMIT):
    """`value` as text cut to `limit` characters (None stays None)."""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def first(items, n):
    """The first n items of a list and how many were left out: (items, omitted)."""
    items = list(items or [])
    return items[:n], max(0, len(items) - n)


def names(refs):
    """The `name` of each ref dict in a list (missing names skipped)."""
    return [r.get("name") for r in refs or [] if isinstance(r, dict) and r.get("name")]


def to_number(text):
    """int or float for a numeric string, else the string unchanged."""
    if not isinstance(text, str):
        return text
    s = text.strip()
    if not s:
        return s
    try:
        return int(s)
    except ValueError:
        pass
    try:
        if any(c.isdigit() for c in s) and s.lower() not in ("nan", "inf", "-inf", "infinity"):
            return float(s)
    except ValueError:
        pass
    return s


def as_bool(value):
    """True/False for booleans and the strings true/false/enabled/disabled, else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "enabled", "yes", "on", "1"):
            return True
        if v in ("false", "disabled", "no", "off", "0"):
            return False
    return None
