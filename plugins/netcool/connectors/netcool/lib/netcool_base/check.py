"""check: what the connection's ObjectServer user may do, one verdict per declared rule.

A rule is one object permission on one table, `{table: alerts.status, permission: select}` (ObjectServer roles
are granted SELECT, INSERT, UPDATE and DELETE per table). The check proves `select` with one zero-row read
per table it knows how to probe (`GET .../alerts/status?collist=Serial&filter=Serial < 0`): a rowset is
`granted`, HTTP 403 `denied`. It always reads alerts.status first, which also proves the user and password
(401 fails the check) and names the ObjectServer that answered (`osname`). Everything else is `unverified`:
insert, update and delete (the check never writes), tables it has no probe for, and a table that answered 404.
It does not read `security.*` or `catalog.security_permissions`, where the exact grants live: a read-only user
normally has no SELECT there.
"""

from runwhen_capability import permissions
from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError
from .util import stamp

MAX_RULES = 500
DEFAULT_TABLE = "alerts.status"
# The cheapest read that proves SELECT on each table: one narrow column, a condition no row meets.
PROBES = {
    "alerts.status": ("Serial", "Serial < 0"),
    "alerts.journal": ("Serial", "Serial < 0"),
    "alerts.details": ("Identifier", "Identifier = ''"),
}
OBJECT_PERMISSIONS = ("select", "insert", "update", "delete")


def _entry(rule, verdict, evidence):
    try:
        return permissions.verdict(rule, verdict, evidence=evidence)
    except RwError:
        plain = {str(k): str(v) for k, v in rule.items()}
        return {"hash": permission_hash(plain), "rule": plain, "verdict": verdict, "evidence": evidence}


def parse_rule(rule):
    """(table, permission) for a rule in this connector's shape, else None."""
    if set(rule) != {"table", "permission"}:
        return None
    table, permission = rule.get("table"), rule.get("permission")
    if not isinstance(table, str) or not isinstance(permission, str):
        return None
    try:
        client.split_table(table)
    except RwError:
        return None
    return table.strip(), permission.strip().lower()


def _path(table):
    database, name = client.split_table(table)
    return f"GET /objectserver/restapi/{database}/{name}"


def probe(ctx, table):
    """(verdict, evidence, osname) of one zero-row SELECT. Raises for the default table unless it is 403,
    so a bad password or an unreachable interface fails the check instead of reporting verdicts."""
    column, condition = PROBES[table]
    try:
        rowset = client.table(ctx, table, filter=condition, collist=[column])
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if status == 403:
            return "denied", f"{_path(table)} was refused (HTTP 403): {exc.message}", None
        if table == DEFAULT_TABLE:
            raise
        if status == 404:
            return "unverified", f"{_path(table)} answered 404 ({exc.message}): the table may not exist here", None
        ctx.error(exc.code, f"probing {table}: {exc.message}", scope=table, details=exc.details)
        return "unverified", f"{_path(table)} failed ({exc.code}): {exc.message}", None
    return (
        "granted",
        f"{_path(table)} with collist={column} and filter {condition} answered with a rowset",
        str(rowset.get("osname") or ""),
    )


def check(ctx, rules, configured_objectserver="", username=""):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]
    parsed = [parse_rule(r) for r in rules]

    tables = [DEFAULT_TABLE]
    for item in parsed:
        if item and item[1] == "select" and item[0] in PROBES and item[0] not in tables:
            tables.append(item[0])
    results, osname = {}, ""
    for table in tables:
        verdict, evidence, name = probe(ctx, table)
        results[table] = (verdict, evidence)
        if table == DEFAULT_TABLE and name:
            osname = name

    out = []
    for rule, item in zip(rules, parsed):
        if item is None:
            out.append(_entry(rule, "unverified", "not evaluated: not a Netcool {table, permission} rule"))
            continue
        table, permission = item
        if permission not in OBJECT_PERMISSIONS:
            out.append(_entry(rule, "unverified", f"not evaluated: {permission!r} is not select, insert, update or delete"))
        elif permission != "select":
            out.append(
                _entry(
                    rule,
                    "unverified",
                    f"not probed: the check never writes, and the grants for {permission.upper()} on {table} are in "
                    "catalog.security_permissions, which a read-only user cannot read",
                )
            )
        elif table in results:
            verdict, evidence = results[table]
            out.append(_entry(rule, verdict, evidence))
        else:
            out.append(
                _entry(
                    rule,
                    "unverified",
                    f"not probed: the check reads only {', '.join(PROBES)}; {table} has no probe",
                )
            )

    configured = str(configured_objectserver or "").strip()
    if configured and osname and configured.upper() != osname.upper():
        ctx.error(
            "invalid_input",
            f"the interface at objectserverUrl answers for ObjectServer {osname}, but the connection names "
            f"{configured}: check the URL (a backup or another tier's ObjectServer?) or the objectserver input",
        )
    principal = {"objectserver": osname}
    if configured:
        principal["configuredObjectserver"] = configured
    if username:
        principal["username"] = username
    return {"access": {"checkedAt": stamp(ctx.now()), "rules": out}, "principal": principal}
