"""Pure parts of netcool_base and the auth script, with the real SDK's RwError."""

import base64
import importlib.util
import json
import subprocess
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/netcool/lib/netcool_base"
SPEC = importlib.util.spec_from_file_location(
    "netcool_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("netcool_unit.util")
client = importlib.import_module("netcool_unit.client")
alerts = importlib.import_module("netcool_unit.alerts")
check = importlib.import_module("netcool_unit.check")
explore = importlib.import_module("netcool_unit.explore")
events = importlib.import_module("netcool_unit.events")

AUTH_SPEC = importlib.util.spec_from_file_location("netcool_auth", ROOT / "connectors/netcool/auth/basic.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 5, 40, 0, tzinfo=timezone.utc)
NOW_S = int(NOW.timestamp())


class Ctx:
    """Answers each curl call with the next (status, body) and records the decoded queries."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []
        self.recorded = []

    def now(self):
        return NOW

    def error(self, code, message, **kw):
        self.recorded.append((code, message))

    def run(self, argv, timeout=None, check=None):
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, text + f"\n{status}\n", "")

    def query(self, i=-1):
        url = self.urls[i]
        path, _, query = url.partition("?")
        return path, dict(urllib.parse.parse_qsl(query))


def rowset(rows, osname="NCOMS"):
    cols = sorted({k for r in rows for k in r})
    return {"rowset": {"osname": osname, "dbname": "alerts", "tblname": "status", "affectedRows": len(rows),
                       "coldesc": [{"name": c, "type": "string", "size": 64} for c in cols], "rows": rows}}


def row(serial, sev=5, sc=1796880238, tally=1, ack=0, kind=1, node="ukapp01", **extra):
    out = {"Serial": serial, "Identifier": f"ZBX:{node}:{serial}", "Node": node, "Severity": sev,
           "Summary": f"alert {serial}", "Type": kind, "Tally": tally, "Acknowledged": ack, "StateChange": sc,
           "FirstOccurrence": sc, "LastOccurrence": sc, "Manager": "Zabbix", "AlertGroup": "Zabbix",
           "Location": "uk-dc", "Service": "Treasury", "ServerName": "NCOMS", "ServerSerial": serial,
           "ExtendedAttr": 'ZabbixEventId="8812001";class="os"'}
    out.update(extra)
    return out


# --- util ---------------------------------------------------------------------------------


def test_quote_and_lists():
    assert util.quote("it's") == "'it''s'"
    assert util.in_list("Node", ["a"]) == "Node = 'a'"
    assert util.in_list("Node", ["a", "b'c"]) == "Node IN ('a', 'b''c')"
    assert util.in_list("Node", []) == ""
    assert util.conjoin("A = 1", "", "B = 2") == "(A = 1) AND (B = 2)"
    assert util.conjoin("A = 1") == "A = 1"
    with pytest.raises(RwError):
        util.quote("a\nb")


def test_severity_and_names():
    assert util.severity("critical", "x") == 5
    assert util.severity("3", "x") == 3
    assert util.severity_name(4) == "Major"
    assert util.type_name(2) == "Resolution"
    with pytest.raises(RwError):
        util.severity("9", "x")
    with pytest.raises(RwError):
        util.severity("urgent", "x")


def test_times_and_durations():
    assert util.iso(1796880238) == "2026-12-10T05:23:58Z"
    assert util.iso(0) is None
    assert util.duration("2h", "since") == 7200
    assert util.duration("", "since") == 0
    with pytest.raises(RwError):
        util.duration("2 hours", "since")


def test_nvp_and_orderby():
    assert util.nvp('ZabbixEventId="8812001";class="os";q="a\\"b"') == {
        "ZabbixEventId": "8812001", "class": "os", "q": 'a"b'}
    assert util.orderby("Severity desc, LastOccurrence") == "Severity DESC, LastOccurrence ASC"
    with pytest.raises(RwError):
        util.orderby("Severity; drop")
    with pytest.raises(RwError):
        util.collist("Node, Summary)")


# --- client -------------------------------------------------------------------------------


def test_url_is_a_template_with_encoded_query():
    url = client.url_for("alerts.status", {"filter": "Node = '{{x}}'", "collist": "Serial,Node"})
    assert url.startswith("{{NETCOOL_OBJECTSERVER_URL:trim}}/alerts/status?collist=Serial%2CNode&filter=")
    assert "{{x}}" not in url
    assert client.url_for("alerts.status", key="12510:NCOMS").endswith("/alerts/status/kf/12510%3ANCOMS")
    with pytest.raises(RwError):
        client.url_for("alerts/status")


def test_secret_never_in_argv():
    argv = client.argv_for("alerts.status", {"filter": "Severity > 0"})
    assert "--expand-header" in argv and "Authorization: {{NETCOOL_AUTH:trim}}" in argv
    assert not any("Basic " in a for a in argv)


@pytest.mark.parametrize(
    "status,body,code",
    [
        (401, {"error": "Unauthorized"}, "permission_denied"),
        (403, {"statusCode": 403, "message": "Forbidden"}, "permission_denied"),
        (404, {"statusCode": 404, "message": "Not found"}, "not_found"),
        (400, {"statusCode": 400, "message": "Referenced object not found.", "moreInfo": "Column 'X'"}, "invalid_input"),
        (500, {"statusCode": 500, "message": "Internal error"}, "internal"),
        (503, "<html>down</html>", "unreachable"),
    ],
)
def test_error_mapping(status, body, code):
    with pytest.raises(RwError) as info:
        client.table(Ctx([(status, body)]), "alerts.status")
    assert info.value.code == code
    assert info.value.details["status"] == status


def test_error_message_joins_message_and_more_info():
    with pytest.raises(RwError) as info:
        client.table(Ctx([(400, {"statusCode": 400, "message": "Bad filter", "moreInfo": "near 'x'"})]), "alerts.status")
    assert info.value.message == "Bad filter: near 'x'"


def test_curl_failures():
    class Down(Ctx):
        def run(self, argv, timeout=None, check=None):
            return subprocess.CompletedProcess(argv, self.rc, "", self.err)

    down = Down([])
    down.rc, down.err = 7, "curl: (7) Failed to connect"
    with pytest.raises(RwError) as info:
        client.table(down, "alerts.status")
    assert info.value.code == "unreachable"
    down.rc, down.err = 2, "curl: option --variable: variable expansion failure"
    with pytest.raises(RwError) as info:
        client.table(down, "alerts.status")
    assert info.value.code == "permission_denied"


# --- alerts -------------------------------------------------------------------------------


def test_compact_row():
    out = alerts.compact(row(3917148))
    assert out["serial"] == 3917148 and out["severityName"] == "Critical"
    assert out["acknowledged"] is False and out["stateChange"] == "2026-12-10T05:23:58Z"
    assert out["key"] == "3917148:NCOMS"
    assert out["extendedAttributes"] == {"ZabbixEventId": "8812001", "class": "os"}
    assert alerts.compact({"Serial": 1})["node"] is None


def test_where_clause():
    clause = alerts.where(node="a,b", min_severity="major", acknowledged="no", since="1h", summary="CPU")
    assert clause == ("(Severity >= 4) AND (Node IN ('a', 'b')) AND (Summary LIKE 'CPU') AND (Acknowledged = 0) "
                      "AND (LastOccurrence >= getdate() - 3600)")
    assert alerts.where(min_severity=0) == ""
    with pytest.raises(RwError):
        alerts.where(extra="Severity > 0; delete from alerts.status")
    with pytest.raises(RwError):
        alerts.where(acknowledged="maybe")


def test_list_alerts_counts_and_cuts():
    ctx = Ctx([(200, rowset([row(1, 5), row(2, 5), row(3, 3)]))])
    out = alerts.list_alerts(ctx, "", "1", "", "", "", "", "", "", "", "", 2)
    assert out["total"] == 3 and out["omitted"] == 1 and len(out["items"]) == 2
    assert out["bySeverity"] == {"Critical": 2, "Minor": 1}
    _, query = ctx.query()
    assert query["filter"] == "Severity >= 1" and query["orderby"] == "Severity DESC, LastOccurrence DESC"


def test_lookup_forms():
    assert alerts.lookup("3917148") == ("serial", "Serial = 3917148", None)
    assert alerts.lookup("3917148:NCOMS") == ("key", "", "3917148:NCOMS")
    assert alerts.lookup("ZBX:ukapp01:system.cpu.util") == (
        "identifier", "Identifier = 'ZBX:ukapp01:system.cpu.util'", None)


def test_get_alert_not_found():
    with pytest.raises(RwError) as info:
        alerts.get_alert(Ctx([(200, rowset([]))]), "1")
    assert info.value.code == "not_found"


# --- check --------------------------------------------------------------------------------


def test_check_verdicts():
    ctx = Ctx([(200, rowset([])), (403, {"statusCode": 403, "message": "Permission denied"})])
    rules = [{"table": "alerts.status", "permission": "select"}, {"table": "alerts.journal", "permission": "select"},
             {"table": "alerts.status", "permission": "update"}, {"table": "custom.mine", "permission": "select"},
             {"scope": "problems.read"}]
    out = check.check(ctx, rules, configured_objectserver="NCOMS", username="runwhen_ro")
    verdicts = [r["verdict"] for r in out["access"]["rules"]]
    assert verdicts == ["granted", "denied", "unverified", "unverified", "unverified"]
    assert out["principal"] == {"objectserver": "NCOMS", "configuredObjectserver": "NCOMS", "username": "runwhen_ro"}
    assert ctx.recorded == []
    assert ctx.query(0)[1] == {"collist": "Serial", "filter": "Serial < 0"}


def test_check_objectserver_mismatch_is_an_error():
    ctx = Ctx([(200, rowset([], osname="AGG_B"))])
    out = check.check(ctx, [{"table": "alerts.status", "permission": "select"}], configured_objectserver="AGG_P")
    assert out["access"]["rules"][0]["verdict"] == "granted"
    assert ctx.recorded and ctx.recorded[0][0] == "invalid_input"


def test_check_bad_password_fails():
    with pytest.raises(RwError) as info:
        check.check(Ctx([(401, {"error": "Unauthorized"})]), [{"table": "alerts.status", "permission": "select"}])
    assert info.value.code == "permission_denied"


def test_check_status_denied_still_reports():
    ctx = Ctx([(403, {"statusCode": 403, "message": "Permission denied"})])
    out = check.check(ctx, [{"table": "alerts.status", "permission": "select"}])
    assert out["access"]["rules"][0]["verdict"] == "denied"
    assert out["principal"] == {"objectserver": ""}


# --- explore ------------------------------------------------------------------------------


def test_explore_allow_list():
    for table in ("security.users", "catalog.security_permissions", "master.names", "tools.actions", "alerts.status/1"):
        with pytest.raises(RwError):
            explore.normalize(table)
    assert explore.normalize("alerts.journal") == "alerts.journal"


def test_explore_bounds_rows():
    rows = [row(i) for i in range(10)]
    ctx = Ctx([(200, rowset(rows))])
    out = explore.query_table(ctx, "alerts.status", "Severity > 0", "", "Serial asc", 4, 200000)
    assert out["truncated"] and out["omitted"] == 6 and len(out["rowset"]["rows"]) == 4
    assert ctx.query()[1]["orderby"] == "Serial ASC"
    with pytest.raises(RwError):
        explore.query_table(Ctx([]), "alerts.status", "1 = 1; delete from alerts.status", "", "", 4, 200000)


# --- events -------------------------------------------------------------------------------


def cursor(at, tracked):
    return events.make_cursor(at, tracked, 1000)


def test_seed_emits_nothing_and_tracks_open_rows():
    ctx = Ctx([(200, rowset([row(10, 5, sc=100), row(11, 3, sc=200), row(12, 4, sc=150, kind=2)]))])
    out, nxt = events.poll(ctx, "changed", "", {"node": ["ukapp01"]}, 300, 1000)
    assert out == []
    at, tracked = events.parse_cursor(nxt)
    assert at == 200 and tracked == {10: [5, 0, 100], 11: [3, 0, 200]}
    assert ctx.query()[1]["filter"] == "(Severity > 0) AND (Node = 'ukapp01')"


def test_seed_without_open_rows_uses_the_poll_time():
    _, nxt = events.poll(Ctx([(200, rowset([]))]), "changed", "", {}, 300, 1000)
    assert events.parse_cursor(nxt) == (NOW_S - 300, {})


def test_changed_transitions():
    before = cursor(1000, {1: [3, 0, 900], 2: [5, 0, 900], 3: [4, 0, 900], 4: [4, 0, 900], 5: [2, 0, 900]})
    rows = [
        row(1, 5, sc=1001, tally=2),         # escalated
        row(2, 0, sc=1002),                  # cleared
        row(3, 4, sc=1003, ack=1),           # acknowledged
        row(4, 4, sc=1004, tally=9),         # dedup only: nothing
        row(6, 4, sc=1005),                  # new
        row(7, 0, sc=1006),                  # cleared, never seen: nothing
        row(8, 1, sc=1007, kind=2),          # resolution row: nothing
    ]
    ctx = Ctx([(200, rowset(rows)), (200, rowset([]))])   # the second read: Serial 5 is gone
    out, nxt = events.poll(ctx, "changed", before, {}, 300, 1000)
    got = [(e["subject"]["key"], e["kind"], e["payload"]["change"]["what"]) for e in out]
    assert got == [("1", "updated", "escalated"), ("2", "closed", "cleared"), ("3", "updated", "acknowledged"),
                   ("6", "created", "new"), ("5", "deleted", "deleted")]
    assert out[0]["version"] == "0000001001.00000002" and out[0]["payload"]["change"]["previousSeverity"] == 3
    assert out[0]["match"] == {"severity": 5, "node": "ukapp01", "alertGroup": "Zabbix", "manager": "Zabbix",
                               "location": "uk-dc", "service": "Treasury"}
    assert out[4]["version"] == f"{NOW_S:010d}.99999999" and out[4]["subject"]["state"] == "Deleted"
    at, tracked = events.parse_cursor(nxt)
    assert at == 1007 and sorted(tracked) == [1, 3, 4, 6]
    assert ctx.query(0)[1]["filter"] == "StateChange >= 700"
    assert ctx.query(1)[1]["filter"] == "Serial IN (5)"


def test_escalated_mode_emits_only_escalations():
    before = cursor(1000, {1: [3, 0, 900], 2: [5, 0, 900]})
    rows = [row(1, 5, sc=1001), row(2, 4, sc=1002), row(6, 5, sc=1003)]
    out, nxt = events.poll(Ctx([(200, rowset(rows))]), "escalated", before, {}, 300, 1000)
    assert [(e["subject"]["key"], e["kind"]) for e in out] == [("1", "created")]
    assert out[0]["match"]["severity"] == 5
    assert sorted(events.parse_cursor(nxt)[1]) == [1, 2, 6]


def test_no_changes_no_events():
    before = cursor(1796880238, {3917148: [5, 0, 1796880238]})
    out, nxt = events.poll(Ctx([(200, rowset([row(3917148)]))]), "changed", before, {}, 300, 1000)
    assert out == [] and nxt == before


def test_cap_keeps_newest_serials():
    nxt = events.make_cursor(1, {s: [5, 0, 1] for s in range(1, 21)}, 10)
    assert sorted(events.parse_cursor(nxt)[1]) == list(range(11, 21))


def test_cut_at_max_events_keeps_the_rest_for_next_run(monkeypatch):
    monkeypatch.setattr(events, "MAX_EVENTS", 2)
    before = cursor(1000, {})
    rows = [row(1, sc=1001), row(2, sc=1002), row(3, sc=1003)]
    out, nxt = events.poll(Ctx([(200, rowset(rows))]), "changed", before, {}, 300, 1000)
    assert [e["subject"]["key"] for e in out] == ["1", "2"]
    at, tracked = events.parse_cursor(nxt)
    assert at == 1002 and sorted(tracked) == [1, 2]


def test_pushdown_ignores_severity():
    assert events.pushdown({"severity": [5], "node": ["a", "b"], "service": ["Pay"]}) == (
        "(Node IN ('a', 'b')) AND (Service = 'Pay')")


def test_bad_cursor():
    with pytest.raises(RwError) as info:
        events.poll(Ctx([]), "changed", '{"v":9}', {}, 300, 1000)
    assert info.value.code == "invalid_input"


# --- auth script --------------------------------------------------------------------------


def test_auth_script_writes_the_environment(tmp_path):
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "username").write_text("runwhen_ro\n")
    (ref / "password").write_text("p:ss w0rd\n")
    out = tmp_path / "env"
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(out), "RW_AUTH_OUT_ERROR": str(tmp_path / "err"),
           "RW_AUTH_INPUT_OBJECTSERVER_URL": "https://netcool.example.com:8080/", "RW_AUTH_INPUT_OBJECTSERVER": "NCOMS"}
    assert auth.main(env) == 0
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert lines["NETCOOL_OBJECTSERVER_URL"] == "https://netcool.example.com:8080/objectserver/restapi"
    assert lines["NETCOOL_OBJECTSERVER"] == "NCOMS" and lines["NETCOOL_USERNAME"] == "runwhen_ro"
    assert base64.b64decode(lines["NETCOOL_AUTH"].split(" ", 1)[1]).decode() == "runwhen_ro:p:ss w0rd"


@pytest.mark.parametrize(
    "url,name",
    [("https://netcool.example.com:8080/objectserver/restapi", "NCOMS"), ("", "NCOMS"),
     ("https://netcool.example.com", "NC OMS")],
)
def test_auth_script_refuses_bad_inputs(tmp_path, url, name):
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "username").write_text("u")
    (ref / "password").write_text("secret-value")
    err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(err),
           "RW_AUTH_INPUT_OBJECTSERVER_URL": url, "RW_AUTH_INPUT_OBJECTSERVER": name}
    assert auth.main(env) == 1
    payload = json.loads(err.read_text())
    assert payload["code"] == "invalid_input" and "secret-value" not in payload["message"]


@pytest.mark.parametrize("keys, named", [
    ({"username": "u"}, "password"),
    ({"password": "secret-value"}, "username"),
    ({"username": "u:x", "password": "secret-value"}, "username"),
    ({"credentials": "u:secret-value"}, "username"),
])
def test_auth_script_refuses_a_credential_without_both_keys(tmp_path, keys, named):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in keys.items():
        (ref / key).write_text(value)
    err = tmp_path / "err"
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(err),
           "RW_AUTH_INPUT_OBJECTSERVER_URL": "https://netcool.example.com:8080"}
    assert auth.main(env) == 1
    payload = json.loads(err.read_text())
    assert payload["code"] == "invalid_input" and named in payload["message"]
    assert "secret-value" not in payload["message"]
