"""query-table: one GET of an allow-listed ObjectServer table with filter, collist and orderby. The explore task.

The allow-list is here in code, not in an input: the alerts tables an event list reads, the catalog that
describes them, and the desktop server groups and service status tables. The security database,
catalog.security_permissions, master.names and master.profiles (users, passwords, permissions) and the tools
tables are never reachable, and nothing but GET is sent (no POST /sql/factory), so the task cannot write.
"""

import json

from . import client
from .errors import RwError
from .util import collist as parse_collist
from .util import orderby as parse_orderby
from .util import text

ALLOWED_TABLES = (
    "alerts.status",
    "alerts.journal",
    "alerts.details",
    "alerts.conversions",
    "alerts.objclass",
    "alerts.resolutions",
    "catalog.databases",
    "catalog.tables",
    "catalog.columns",
    "master.servergroups",
    "service.status",
)
MAX_FILTER = 2000


def normalize(table):
    name = text(table, "table", limit=130)
    if name not in ALLOWED_TABLES:
        raise RwError("invalid_input", f"table {name!r} is not allowed: query-table reads only {', '.join(ALLOWED_TABLES)}")
    return name


def bound(rows, max_rows, max_bytes, head):
    """(rows, omitted): at most max_rows rows, then fewer until the answer fits max_bytes of JSON."""
    kept = rows[:max_rows]
    omitted = len(rows) - len(kept)
    size = len(json.dumps(head, separators=(",", ":"))) + sum(
        len(json.dumps(r, separators=(",", ":"))) + 1 for r in kept
    )
    while kept and size > max_bytes:
        dropped = kept.pop()
        size -= len(json.dumps(dropped, separators=(",", ":"))) + 1
        omitted += 1
    if size > max_bytes:
        raise RwError("invalid_input", f"the answer is larger than maxBytes ({max_bytes}) with no rows; narrow collist")
    return kept, omitted


def query_table(ctx, table, filter_, collist, orderby, max_rows, max_bytes):
    name = normalize(table)
    clause = text(filter_, "filter", required=False, limit=MAX_FILTER)
    if ";" in clause:
        raise RwError("invalid_input", "filter is one WHERE condition: it may not contain ';'")
    cols = parse_collist(collist)
    order = parse_orderby(orderby, "orderby")
    rowset = client.table(ctx, name, filter=clause, collist=cols, orderby=order)
    rows = [r for r in rowset["rows"] if isinstance(r, dict)]
    head = {k: rowset.get(k) for k in ("osname", "dbname", "tblname", "affectedRows", "coldesc")}
    kept, omitted = bound(rows, max_rows, max_bytes, head)
    database, tbl = client.split_table(name)
    return {
        "path": f"/objectserver/restapi/{database}/{tbl}",
        "truncated": omitted > 0,
        "omitted": omitted,
        "rowset": {
            "osname": str(rowset.get("osname") or ""),
            "dbname": str(rowset.get("dbname") or database),
            "tblname": str(rowset.get("tblname") or tbl),
            "affectedRows": rowset.get("affectedRows") if isinstance(rowset.get("affectedRows"), int) else len(rows),
            "coldesc": [c for c in rowset.get("coldesc") or [] if isinstance(c, dict)],
            "rows": kept,
        },
    }
