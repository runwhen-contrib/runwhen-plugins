"""check-permissions: the connecting account's grants (SHOW GRANTS) and a verdict per rule.

A rule is a MySQL privilege (connectors/mysql/schemas/mysql-permission.json):

    {"privilege": "PROCESS"}                                   global (ON *.*)
    {"privilege": "SELECT", "schema": "performance_schema"}     on a schema (ON `schema`.*), or held globally

SHOW GRANTS for the current account needs no privilege. Its lines are parsed (static privileges, dynamic ones such
as BACKUP_ADMIN, ALL PRIVILEGES, schema patterns with % and _, role grants). Privileges that come only through a role
are not expanded (SHOW GRANTS ... USING would need the role names first): a rule the direct grants do not cover is
`unverified` when the account has roles, `denied` when it has none.
"""

from collections.abc import Mapping
import re

from runwhen_capability.contracts import permission_hash

from .db import run_queries
from .errors import RwError

MAX_RULES = 500
EVIDENCE_LIMIT = 400
GRANTS_SQL = "SHOW GRANTS"
_GRANT = re.compile(r"^GRANT (?P<privs>.+?) ON (?P<on>\S+) TO (?P<to>\S+)(?P<opt> WITH GRANT OPTION)?\s*$", re.I)
_ROLE = re.compile(r"^GRANT (?P<roles>`[^`]+`@`[^`]*`(?:\s*,\s*`[^`]+`@`[^`]*`)*) TO (?P<to>\S+)", re.I)
_PRIV = re.compile(r"^[A-Z][A-Z_ ]*[A-Z]$")


def plain(value):
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def _trim(text, limit=EVIDENCE_LIMIT):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _unquote(name):
    name = name.strip()
    if len(name) >= 2 and name[0] == name[-1] and name[0] in "`'\"":
        return name[1:-1].replace(name[0] * 2, name[0])
    return name


def parse_grants(lines):
    """{"global": set, "schemas": {pattern: set}, "tables": {"db.table": set}, "roles": [..], "lines": n}"""
    out = {"global": set(), "schemas": {}, "tables": {}, "roles": [], "lines": 0}
    for line in lines:
        line = str(line).strip().rstrip(";")
        if not line:
            continue
        out["lines"] += 1
        m = _GRANT.match(line)
        if m is None:
            r = _ROLE.match(line)
            if r:
                out["roles"] += [x.strip() for x in r.group("roles").split(",")]
            continue
        privs = {p.strip().upper() for p in re.split(r",(?![^(]*\))", m.group("privs"))}
        privs = {re.sub(r"\s*\(.*\)$", "", p) for p in privs}            # column grants: SELECT (`a`, `b`)
        if "ALL" in privs or "ALL PRIVILEGES" in privs:
            privs.add("ALL")
        on = m.group("on")
        if on == "*.*":
            out["global"] |= privs
            continue
        db, _, table = on.partition(".")
        db = _unquote(db)
        if _unquote(table) == "*":
            out["schemas"].setdefault(db, set()).update(privs)
        else:
            out["tables"].setdefault(f"{db}.{_unquote(table)}", set()).update(privs)
    return out


def _like(pattern, name):
    rx = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern.replace("\\_", "\x00")).replace("\x00", "_")
    return re.fullmatch(rx, name, re.I) is not None


def parse_rule(rule):
    """(privilege, schema or None), or (None, reason)."""
    priv = rule.get("privilege")
    if not isinstance(priv, str) or not _PRIV.match(priv.strip().upper()):
        return None, "privilege must be a MySQL privilege name such as PROCESS or SELECT"
    extra = set(rule) - {"privilege", "schema"}
    if extra:
        return None, f"unknown key(s) {', '.join(sorted(extra))}"
    schema = rule.get("schema")
    if schema is not None and (not isinstance(schema, str) or not 0 < len(schema) <= 64):
        return None, "schema must be a schema name"
    return (" ".join(priv.upper().split()), schema), None


def verdict(parsed, grants):
    """(verdict, evidence) for one parsed rule."""
    priv, schema = parsed
    g = grants["global"]
    if "ALL" in g or priv in g:
        held = "ALL PRIVILEGES" if priv not in g else priv
        return "granted", f"{held} ON *.*"
    if schema is not None:
        for pattern, privs in grants["schemas"].items():
            if _like(pattern, schema) and (priv in privs or "ALL" in privs):
                return "granted", f"{priv if priv in privs else 'ALL PRIVILEGES'} ON `{pattern}`.*"
    where = "*.*" if schema is None else f"`{schema}`.* or *.*"
    if grants["roles"]:
        return "unverified", (f"no direct grant of {priv} ON {where}; the account also has role(s) "
                              f"{', '.join(grants['roles'][:5])}, which are not expanded")
    return "denied", f"SHOW GRANTS has no {priv} ON {where}"


def _entry(rule):
    try:
        return permission_hash(rule), rule, None
    except (ValueError, TypeError) as exc:
        return permission_hash(str(rule)), str(rule), f"the rule cannot be hashed: {exc}"


def check(ctx, rules):
    """The rw.access.v1 report: one entry per rule, in input order."""
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise RwError("invalid_input", f"rules must be a list of at most {MAX_RULES} rules")
    rules = [plain(r) for r in rules]
    if any(not isinstance(r, dict) or not r for r in rules):
        raise RwError("invalid_input", "every rule must be a non-empty object")
    res = run_queries(ctx, {"grants": GRANTS_SQL, "user": "SELECT CURRENT_USER() AS account"})
    lines = [next(iter(r.values())) for r in res.rows("grants")]
    account = (res.rows_or_none("user") or [{}])[0].get("account")
    grants = parse_grants(lines)
    out = []
    for rule in rules:
        digest, shown, why = _entry(rule)
        parsed = None
        if why is None:
            parsed, why = parse_rule(rule)
        entry = {"hash": digest, "rule": shown}
        if parsed is None:
            entry.update(verdict="unverified", evidence=_trim(f"not evaluated: {why}"))
        else:
            v, evidence = verdict(parsed, grants)
            entry.update(verdict=v, evidence=_trim(f"{account}: {evidence}" if account else evidence))
        out.append(entry)
    return {"checkedAt": ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "rules": out}
