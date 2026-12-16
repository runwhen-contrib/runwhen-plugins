"""The run's reference time and timestamp helpers (never the wall clock)."""

from datetime import datetime, timezone


def reference_time(ctx):
    """ctx.now(): one aware UTC instant fixed for the run, so a replay is reproducible."""
    now = getattr(ctx, "now", None)
    if callable(now):
        value = now()
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)  # pragma: no cover - SDKs without ctx.now()


def parse_time(text):
    """An aware datetime from an RFC 3339 / ISO 8601 string, or None."""
    if not isinstance(text, str) or not text:
        return None
    value = text.strip().replace("Z", "+00:00")
    # Python < 3.11 rejects more than 6 fractional digits; kubectl --timestamps prints 9.
    if "." in value:
        head, _, tail = value.partition(".")
        digits = ""
        rest = ""
        for i, ch in enumerate(tail):
            if ch.isdigit():
                digits += ch
            else:
                rest = tail[i:]
                break
        value = f"{head}.{digits[:6] or '0'}{rest}"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try:
            parsed = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            try:
                parsed = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def iso(value):
    """RFC 3339 UTC text for an aware datetime (None passes through)."""
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def days_between(later, earlier):
    """Whole and fractional days from `earlier` to `later` (rounded to 0.1), or None."""
    if later is None or earlier is None:
        return None
    return round((later - earlier).total_seconds() / 86400.0, 1)
