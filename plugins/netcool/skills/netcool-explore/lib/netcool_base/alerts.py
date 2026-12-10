"""alerts.status: the compact alert an agent reads, list-alerts and get-alert.

https://www.ibm.com/docs/en/SSSHTQ_8.1.0/omnibus/wip/common/reference/omn_ref_tab_alertsstatus.html
"""

import re

from . import client
from .errors import RwError
from .util import (
    RESOLUTION_TYPES,
    SEVERITIES,
    as_int,
    clamp,
    conjoin,
    duration,
    in_list,
    iso,
    nvp,
    orderby,
    quote,
    severity,
    severity_name,
    split,
    text,
    type_name,
)

TABLE = "alerts.status"
# The columns list-alerts reads: what an operator's event list shows, nothing per-probe.
LIST_COLUMNS = (
    "Serial", "Identifier", "Node", "NodeAlias", "Manager", "Agent", "AlertGroup", "AlertKey", "Severity",
    "Summary", "Type", "Tally", "FirstOccurrence", "LastOccurrence", "StateChange", "Acknowledged", "OwnerUID",
    "OwnerGID", "Location", "Customer", "Service", "SuppressEscl", "ServerName", "ServerSerial", "URL",
)
# The polls also carry ExtendedAttr: the probe's name-value pairs (source event ids, tags).
EVENT_COLUMNS = LIST_COLUMNS + ("ExtendedAttr",)
DEFAULT_ORDER = "Severity DESC, LastOccurrence DESC"
MAX_LIMIT = 1000
MAX_FILTER = 2000
KEY = re.compile(r"^([0-9]+):([A-Za-z_][A-Za-z0-9_]*)$")

_STRINGS = {
    "identifier": "Identifier", "node": "Node", "nodeAlias": "NodeAlias", "manager": "Manager", "agent": "Agent",
    "alertGroup": "AlertGroup", "alertKey": "AlertKey", "summary": "Summary", "location": "Location",
    "customer": "Customer", "service": "Service", "serverName": "ServerName", "url": "URL",
}
_INTEGERS = {
    "tally": "Tally", "ownerUid": "OwnerUID", "ownerGid": "OwnerGID", "suppressEscl": "SuppressEscl",
    "serverSerial": "ServerSerial",
}
_TIMES = {"firstOccurrence": "FirstOccurrence", "lastOccurrence": "LastOccurrence", "stateChange": "StateChange"}


def compact(row):
    """A row as tasks and events return it: camelCase, times in RFC 3339, names for codes. A column the
    row does not carry (an older schema, a narrower collist) is null."""
    out = {"serial": as_int(row.get("Serial"))}
    for key, col in _STRINGS.items():
        out[key] = None if row.get(col) is None else str(row[col])
    sev = row.get("Severity")
    out["severity"] = None if sev is None else as_int(sev)
    out["severityName"] = None if sev is None else severity_name(sev)
    kind = row.get("Type")
    out["type"] = None if kind is None else as_int(kind)
    out["typeName"] = None if kind is None else type_name(kind)
    for key, col in _INTEGERS.items():
        out[key] = None if row.get(col) is None else as_int(row[col])
    for key, col in _TIMES.items():
        out[key] = iso(row.get(col))
    ack = row.get("Acknowledged")
    out["acknowledged"] = None if ack is None else as_int(ack) == 1
    # The row element key of alerts.status (GET .../alerts/status/kf/<ServerSerial>:<ServerName>).
    out["key"] = (
        f"{as_int(row['ServerSerial'])}:{row['ServerName']}"
        if row.get("ServerSerial") is not None and row.get("ServerName")
        else None
    )
    if "ExtendedAttr" in row:
        out["extendedAttributes"] = nvp(row.get("ExtendedAttr"))
    return out


def is_resolution(row):
    return as_int(row.get("Type"), -1) in RESOLUTION_TYPES


def where(node="", min_severity=1, alert_group="", manager="", location="", summary="", acknowledged="",
          since="", extra=""):
    """The WHERE clause list-alerts sends."""
    minimum = severity(min_severity, "minSeverity")
    ack = text(acknowledged, "acknowledged", required=False).lower()
    if ack not in ("", "yes", "no", "true", "false"):
        raise RwError("invalid_input", f"acknowledged must be yes, no or empty; got {acknowledged!r}")
    seconds = duration(since, "since")
    pattern = text(summary, "summary", required=False, limit=255)
    extra = text(extra, "filter", required=False, limit=MAX_FILTER)
    if ";" in extra:
        raise RwError("invalid_input", "filter is one WHERE condition: it may not contain ';'")
    return conjoin(
        f"Severity >= {minimum}" if minimum > 0 else "",
        in_list("Node", split(node)),
        in_list("AlertGroup", split(alert_group)),
        in_list("Manager", split(manager)),
        in_list("Location", split(location)),
        f"Summary LIKE {quote(pattern)}" if pattern else "",
        {"yes": "Acknowledged = 1", "true": "Acknowledged = 1", "no": "Acknowledged = 0",
         "false": "Acknowledged = 0"}.get(ack, ""),
        f"LastOccurrence >= getdate() - {seconds}" if seconds else "",
        extra,
    )


def list_alerts(ctx, node, min_severity, alert_group, manager, location, summary, acknowledged, since, extra,
                order_by, limit):
    """alerts.status rows matching the inputs, sorted, at most `limit`, with counts by severity over all of
    them. The interface has no row limit: the whole match is read, then cut."""
    limit = clamp(limit, 1, MAX_LIMIT, "limit")
    clause = where(node, min_severity, alert_group, manager, location, summary, acknowledged, since, extra)
    order = orderby(order_by or DEFAULT_ORDER)
    rowset = client.table(ctx, TABLE, filter=clause, collist=LIST_COLUMNS, orderby=order)
    rows = [compact(r) for r in rowset["rows"] if isinstance(r, dict)]
    counts = {}
    for number, name in sorted(SEVERITIES.items(), reverse=True):
        found = sum(1 for r in rows if r["severity"] == number)
        if found:
            counts[name] = found
    return {
        "objectserver": str(rowset.get("osname") or ""),
        "filter": clause,
        "orderBy": order,
        "total": len(rows),
        "omitted": max(len(rows) - limit, 0),
        "bySeverity": counts,
        "items": rows[:limit],
    }


def lookup(alert):
    """(how, filter, key) for get-alert's `alert`: a Serial, a ServerSerial:ServerName key, or an Identifier."""
    value = text(alert, "alert", limit=255)
    if value.isdigit():
        return "serial", f"Serial = {int(value)}", None
    if KEY.match(value):
        return "key", "", value
    return "identifier", f"Identifier = {quote(value)}", None


def get_alert(ctx, alert):
    """One row with every column: the compact alert, its ExtendedAttr pairs and `columns` as the ObjectServer
    named them."""
    how, clause, key = lookup(alert)
    rowset = client.table(ctx, TABLE, filter=clause, key=key)
    rows = [r for r in rowset["rows"] if isinstance(r, dict)]
    if not rows:
        described = {"serial": "Serial", "key": "key field (ServerSerial:ServerName)", "identifier": "Identifier"}
        raise RwError("not_found", f"no alert in alerts.status with {described[how]} {text(alert, 'alert')}")
    row = rows[0]
    out = compact(row)
    out["extendedAttributes"] = nvp(row.get("ExtendedAttr"))
    out["resolution"] = is_resolution(row)
    out["objectserver"] = str(rowset.get("osname") or "")
    out["lookup"] = how
    out["columns"] = {str(k): v for k, v in row.items()}
    return out
