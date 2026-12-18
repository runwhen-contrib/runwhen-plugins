"""Bounded text helpers."""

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
