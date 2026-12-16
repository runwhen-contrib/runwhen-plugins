"""Port counters over time: GET telemetry?type=history, summarized per port and attribute.

https://networking-docs.nvidia.com/ufmenterpriserestapi/6.26.1/telemetry-rest-api

UFM documents the history answer as {"data": {"<time>": {"Port": {"<port>": {"statistics":
{"<attribute>": value}}}}}, "members": [...]}; some deployments answer per member instead,
{"<port>": {"<attribute>": [[epoch seconds, value], ...]}}. Both become
{port: {attribute: [(RFC 3339 time, value), ...]}} oldest first.
"""

import re

from . import client
from .errors import RwError
from .util import bare_guid, relative_time, ufm_time

# The counters that show a failing link, and its effective BER (UFM telemetry names).
DEFAULT_ATTRIBUTES = (
    "SymbolErrorCounter",
    "LinkDownedCounter",
    "LinkErrorRecoveryCounter",
    "PortRcvErrors",
    "Effective_BER",
)
ATTRIBUTE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
MAX_MEMBERS = 20
MAX_ATTRIBUTES = 20


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def parse(doc):
    """{port: {attribute: [(time, value), ...]}} from either answer shape."""
    out = {}
    if isinstance(doc, dict) and isinstance(doc.get("data"), dict):
        for when, by_class in doc["data"].items():
            at = ufm_time(when)
            for members in (by_class or {}).values() if isinstance(by_class, dict) else []:
                for member, body in (members or {}).items() if isinstance(members, dict) else []:
                    stats = (body or {}).get("statistics") if isinstance(body, dict) else None
                    for attr, value in (stats or {}).items():
                        number = _number(value)
                        if at and number is not None:
                            out.setdefault(str(member), {}).setdefault(str(attr), []).append((at, number))
    elif isinstance(doc, dict):
        for member, attrs in doc.items():
            if not isinstance(attrs, dict):
                continue
            for attr, points in attrs.items():
                for point in points if isinstance(points, list) else []:
                    if isinstance(point, (list, tuple)) and len(point) == 2:
                        at, number = ufm_time(point[0]), _number(point[1])
                        if at and number is not None:
                            out.setdefault(str(member), {}).setdefault(str(attr), []).append((at, number))
    else:
        raise RwError("internal", "UFM's telemetry answer is not an object")
    for attrs in out.values():
        for attr, points in attrs.items():
            attrs[attr] = sorted(points)
    return out


def summarize(series, max_points):
    """{port: {attribute: {first, last, min, max, delta, samples, firstAt, lastAt, points?}}}.
    `delta` is last - first: the growth of a counter over the window (meaningless for a gauge
    such as Effective_BER, where first/last/max are what to read)."""
    out = {}
    for member, attrs in series.items():
        out[member] = {}
        for attr, points in attrs.items():
            values = [v for _, v in points]
            row = {
                "first": values[0],
                "last": values[-1],
                "min": min(values),
                "max": max(values),
                "delta": values[-1] - values[0],
                "samples": len(values),
                "firstAt": points[0][0],
                "lastAt": points[-1][0],
            }
            if max_points:
                row["points"] = [{"at": t, "value": v} for t, v in points[-max_points:]]
            out[member][attr] = row
    return out


def members_of(ports):
    names = []
    for port in ports or []:
        value = str(port or "").strip()
        if not value:
            continue
        if not re.match(r"^(0x)?[0-9a-fA-F]{16}_[0-9]{1,4}$", value):
            raise RwError("invalid_input", f"ports must be UFM port names (<node GUID>_<port number>); got {value!r}")
        if bare_guid(value) not in names:
            names.append(bare_guid(value))
    if not names:
        raise RwError("invalid_input", "ports needs at least one port name")
    if len(names) > MAX_MEMBERS:
        raise RwError("invalid_input", f"ports takes at most {MAX_MEMBERS} port names")
    return names


def attributes_of(attributes):
    names = [str(a).strip() for a in attributes or [] if str(a).strip()] or list(DEFAULT_ATTRIBUTES)
    for name in names:
        if not ATTRIBUTE.match(name):
            raise RwError("invalid_input", f"attribute {name!r} is not a UFM telemetry attribute name")
    if len(names) > MAX_ATTRIBUTES:
        raise RwError("invalid_input", f"attributes takes at most {MAX_ATTRIBUTES} names")
    return list(dict.fromkeys(names))


def history(ctx, members, attributes, start, end):
    params = {
        "type": "history",
        "membersType": "Ports",
        "attributes": client.list_param(attributes),
        "members": client.list_param(members),
        "start_time": start,
        "end_time": end,
    }
    return parse(client.get(ctx, "telemetry", params))


def port_telemetry(ctx, ports, attributes, start, end, max_points):
    members = members_of(ports)
    attrs = attributes_of(attributes)
    start = relative_time(start, "start", "-1h")
    end = relative_time(end, "end", "-0min") if str(end or "").strip() else ""
    series = history(ctx, members, attrs, start, end)
    summary = summarize(series, max_points)
    if not any(summary.get(m) for m in members):
        raise RwError("not_found", f"UFM returned no telemetry for {', '.join(members)} between {start} and {end or 'now'}")
    rows = []
    for member in members:
        found = summary.get(member)
        if not found:
            ctx.error("not_found", f"UFM returned no telemetry for port {member}", scope=member)
        rows.append({"port": member, "attributes": found or {}})
    return {"start": start, "end": end or "now", "attributes": attrs, "ports": rows}
