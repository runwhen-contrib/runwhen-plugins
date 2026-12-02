"""check: one limit-1 read per table the rules name, and the verdicts built from them."""

from runwhen_capability.contracts import permission_hash

from . import client
from .errors import RwError

MAX_RULES = 500
PRINCIPAL_ENV = "SNOW_USERNAME"
# Always read, whatever the rules ask: the principal's own record, and the two tables the
# triggers poll.
BASE_TABLES = ("sys_user", "incident", "task_sla")
WRITE_EVIDENCE = (
    "ServiceNow reports no role grants through the Table API and this check never mutates, "
    "so write access is not verified"
)


def _entry(rule):
    try:
        return permission_hash(rule), rule
    except (ValueError, TypeError):
        plain = {str(k): str(v) for k, v in rule.items()}
        return permission_hash(plain), plain


def _probe(ctx, table, who):
    """(verdict, evidence, the principal's sys_user row or None) of one read of `table`."""
    query = f"user_name={who}" if table == "sys_user" and who else ""
    try:
        rows = client.rows(
            ctx, table, query, ["sys_id"] if table != "sys_user" else (), 1, display="all"
        )
    except RwError as exc:
        status = (exc.details or {}).get("status")
        if exc.code == "permission_denied" and status == 403:
            return "denied", f"reading {table} was refused (HTTP 403): {exc}", None
        raise
    if table == "sys_user" and who:
        if rows:
            return "granted", f"{table} read as {who}", rows[0]
        return "unverified", f"the read answered but returned no sys_user row for {who}", None
    return "granted", f"a limit-1 read of {table} answered", None


def check(ctx, rules, who):
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    rules = [dict(r) for r in rules]

    wanted = list(BASE_TABLES)
    for rule in rules:
        table = rule.get("table")
        if rule.get("access") == "read" and isinstance(table, str) and table not in wanted:
            wanted.append(table)
    probes = {}
    for table in wanted:
        try:
            probes[table] = _probe(ctx, table, who)
        except RwError as exc:
            if table in BASE_TABLES or exc.code != "not_found":
                raise
            probes[table] = ("unverified", f"{table} is not a table of this instance", None)

    out = []
    for rule in rules:
        digest, shown = _entry(rule)
        entry = {"hash": digest, "rule": shown}
        table, access = shown.get("table"), shown.get("access")
        if access == "read" and table in probes:
            verdict, evidence, _ = probes[table]
            entry.update(verdict=verdict, evidence=evidence)
        elif access == "write" and isinstance(table, str):
            entry.update(verdict="unverified", evidence=WRITE_EVIDENCE)
        else:
            entry.update(
                verdict="unverified", evidence="not evaluated: not a ServiceNow permission"
            )
        out.append(entry)

    result = {"access": {"checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "rules": out}}
    user = probes["sys_user"][2]
    if user:
        result["principal"] = {
            "user_name": client_value(user, "user_name") or who,
            "name": client_display(user, "name"),
            "sys_id": client_value(user, "sys_id"),
        }
    return result


def client_value(row, name):
    field = row.get(name)
    return str(field.get("value") or "") if isinstance(field, dict) else str(field or "")


def client_display(row, name):
    field = row.get(name)
    return str(field.get("display_value") or "") if isinstance(field, dict) else str(field or "")
