from mysql_base.permissions import parse_grants, parse_rule, verdict

GRANTS = [
    "GRANT PROCESS, REPLICATION CLIENT ON *.* TO `runwhen_ro`@`%`",
    "GRANT SELECT ON `performance_schema`.* TO `runwhen_ro`@`%`",
    "GRANT SELECT, EXECUTE ON `sys`.* TO `runwhen_ro`@`%`",
    "GRANT SELECT ON `app\\_%`.* TO `runwhen_ro`@`%`",
    "GRANT SELECT (`a`, `b`) ON `crm`.`accounts` TO `runwhen_ro`@`%`",
]


def v(rule, lines=GRANTS):
    parsed, why = parse_rule(rule)
    assert why is None
    return verdict(parsed, parse_grants(lines))[0]


def test_global_and_schema_privileges():
    assert v({"privilege": "PROCESS"}) == "granted"
    assert v({"privilege": "replication client"}) == "granted"
    assert v({"privilege": "SELECT", "schema": "performance_schema"}) == "granted"
    assert v({"privilege": "EXECUTE", "schema": "sys"}) == "granted"
    assert v({"privilege": "SELECT", "schema": "app_orders"}) == "granted"       # wildcard schema grant
    assert v({"privilege": "SELECT", "schema": "crm"}) == "denied"               # a table grant is not a schema grant
    assert v({"privilege": "SUPER"}) == "denied"


def test_all_privileges_and_roles():
    assert v({"privilege": "CONNECTION_ADMIN"}, ["GRANT ALL PRIVILEGES ON *.* TO `root`@`%` WITH GRANT OPTION"]) == "granted"
    roles = ["GRANT USAGE ON *.* TO `m`@`%`", "GRANT `monitoring`@`%` TO `m`@`%`"]
    assert v({"privilege": "PROCESS"}, roles) == "unverified"


def test_bad_rules():
    assert parse_rule({"privilege": "drop table x;"})[0] is None
    assert parse_rule({"privilege": "SELECT", "table": "t"})[0] is None
