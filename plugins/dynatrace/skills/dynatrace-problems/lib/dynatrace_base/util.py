"""Small pure helpers: times, selector quoting, bounds. No I/O."""

import re
from datetime import datetime, timezone

from .errors import RwError

_DURATION = re.compile(r"^([1-9][0-9]*)([mhdwMy])$")
_RELATIVE = re.compile(r"^now(-[1-9][0-9]*[mhdwMy](/[mhdwMy])?)?$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?(Z|[+-]\d{2}:?\d{2})?)?$")
_MILLIS = re.compile(r"^[0-9]{10,14}$")


def iso(ms):
    """UTC milliseconds as RFC 3339 with milliseconds and Z; None for a missing or open (-1) time."""
    if ms is None or not isinstance(ms, (int, float)) or ms < 0:
        return None
    moment = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def millis(moment):
    """A datetime as UTC milliseconds."""
    return int(moment.astimezone(timezone.utc).timestamp() * 1000)


def stamp(moment):
    return iso(millis(moment))


def timeframe(value, name):
    """A `from`/`to` value Dynatrace accepts: `now`, `now-2h` (and `now-1d/d`), a duration such as
    `24h` (read as now-24h), an ISO timestamp, or UTC milliseconds. Empty stays empty."""
    text = str(value or "").strip()
    if not text:
        return ""
    if _DURATION.match(text):
        return f"now-{text}"
    if _RELATIVE.match(text) or _ISO.match(text) or _MILLIS.match(text):
        return text
    raise RwError(
        "invalid_input",
        f"{name} must be now, now-<n><m|h|d|w|M|y>, a duration like 24h, an ISO timestamp or "
        f"UTC milliseconds; got {text!r}",
    )


def quote(value):
    """A value for a Dynatrace selector, in double quotes; `~` and `"` are escaped with `~`."""
    text = str(value).replace("~", "~~").replace('"', '~"')
    return f'"{text}"'


def criterion(name, values):
    """`name("a","b")`, or "" when there are no values."""
    values = [v for v in (values or []) if str(v).strip()]
    if not values:
        return ""
    return f"{name}({','.join(quote(v) for v in values)})"


def join(*parts):
    """Selector criteria joined with commas, empty ones left out."""
    return ",".join(p for p in parts if p)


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


def entity_ref(stub):
    """{id, type, name} from Dynatrace's EntityStub ({entityId: {id, type}, name})."""
    if not isinstance(stub, dict):
        return None
    ident = stub.get("entityId") if isinstance(stub.get("entityId"), dict) else {}
    out = {"id": ident.get("id") or "", "type": ident.get("type") or "", "name": stub.get("name") or ""}
    return out if out["id"] else None


def tag_strings(tags):
    """Tags as Dynatrace prints them: `[context]key:value`, or `key:value`, or `key`."""
    out = []
    for tag in tags or []:
        if not isinstance(tag, dict):
            continue
        shown = tag.get("stringRepresentation")
        if not shown:
            key = tag.get("key") or ""
            shown = f"{key}:{tag['value']}" if tag.get("value") else key
            if tag.get("context") and tag["context"] != "CONTEXTLESS":
                shown = f"[{tag['context']}]{shown}"
        if shown and shown not in out:
            out.append(shown)
    return out


def zone_names(zones):
    return [z["name"] for z in zones or [] if isinstance(z, dict) and z.get("name")]
