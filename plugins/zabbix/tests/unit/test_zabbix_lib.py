"""Pure parts of zabbix_base and the auth scripts, with the real SDK's RwError."""

import importlib.util
import io
import json
import subprocess
import sys
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/zabbix/lib/zabbix_base"
SPEC = importlib.util.spec_from_file_location(
    "zabbix_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("zabbix_unit.util")
client = importlib.import_module("zabbix_unit.client")
check = importlib.import_module("zabbix_unit.check")
explore = importlib.import_module("zabbix_unit.explore")
problems = importlib.import_module("zabbix_unit.problems")
hosts = importlib.import_module("zabbix_unit.hosts")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


token_auth = _load("zabbix_auth_token", "connectors/zabbix/auth/api_token.py")
password_auth = _load("zabbix_auth_password", "connectors/zabbix/auth/password.py")

NOW = datetime(2026, 12, 10, 5, 57, 55, tzinfo=timezone.utc)
NOW_S = int(NOW.timestamp())
TOKEN = "0123456789abcdef" * 4


class Ctx:
    """Answers each curl call with the next JSON-RPC result (or {"error": ...}) and records the
    methods called."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.methods = []
        self.errors = []

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, message, scope))

    def run(self, argv, timeout=None, check=None):
        if "--data-binary" in argv:
            sent = json.loads(argv[argv.index("--data-binary") + 1])
            self.methods.append((sent["method"], sent["params"]))
        else:
            self.methods.append(("user.checkAuthentication", None))
        answer = self.answers.pop(0)
        if isinstance(answer, dict) and "error" in answer:
            body = {"jsonrpc": "2.0", "error": answer["error"], "id": 1}
        else:
            body = {"jsonrpc": "2.0", "result": answer, "id": 1}
        return subprocess.CompletedProcess(argv, 0, json.dumps(body) + "\n200", "")


def rpc_error(code, message, data):
    return {"error": {"code": code, "message": message, "data": data}}


# --- util ------------------------------------------------------------------------------------


def test_when_forms():
    assert util.when("24h", "since", NOW_S) == NOW_S - 86400
    assert util.when("now-30m", "since", NOW_S) == NOW_S - 1800
    assert util.when("now", "since", NOW_S) == NOW_S
    assert util.when("2026-12-10T05:00:00Z", "since", NOW_S) == 1796878800
    assert util.when("1796878800", "since", NOW_S) == 1796878800
    assert util.when("1796878800000", "since", NOW_S) == 1796878800
    assert util.when("", "since", NOW_S) is None
    with pytest.raises(RwError) as exc:
        util.when("yesterday", "since", NOW_S)
    assert exc.value.code == "invalid_input"


def test_severities_by_name_and_number():
    assert util.severities("High, disaster") == [4, 5]
    assert util.severities("3,info") == [3, 1]
    assert util.at_least("High") == [4, 5]
    assert util.at_least("") == []
    with pytest.raises(RwError):
        util.severities("critical")


def test_tag_filters_and_strings():
    assert util.tag_filters("env:prod, team") == [
        {"tag": "env", "value": "prod", "operator": 1},
        {"tag": "team", "operator": 4},
    ]
    assert util.tag_strings([{"tag": "class", "value": "os"}, {"tag": "x", "value": ""}]) == ["class:os", "x"]


def test_iso_and_periods():
    assert util.iso("0") is None
    assert util.iso("1796880233") == "2026-12-10T05:23:53Z"
    assert util.period_seconds("7d") == 604800
    assert util.period_seconds("{$HISTORY}") is None


# --- client ----------------------------------------------------------------------------------


def test_argv_keeps_secrets_out_and_body_stable():
    argv = client.argv("host.get", {"output": ["hostid"], "limit": 1})
    assert "{{ZABBIX_URL:trim}}" in argv
    assert "Authorization: Bearer {{ZABBIX_AUTH:trim}}" in argv
    body = argv[argv.index("--data-binary") + 1]
    assert body == '{"id":1,"jsonrpc":"2.0","method":"host.get","params":{"limit":1,"output":["hostid"]}}'
    anonymous = client.argv("apiinfo.version", [], auth=False)
    assert "--expand-header" not in anonymous and "%ZABBIX_AUTH" not in anonymous


def test_check_auth_argv_takes_the_secret_in_an_expanded_body():
    argv = client.check_auth_argv()
    assert "--expand-header" not in argv
    assert '"{{ZABBIX_AUTH_TYPE:trim:json}}":"{{ZABBIX_AUTH:trim:json}}"' in argv[argv.index("--expand-data") + 1]


@pytest.mark.parametrize(
    "code,data,expected",
    [
        (-32602, "Not authorized.", "permission_denied"),
        (-32602, "Session terminated, re-login, please.", "permission_denied"),
        (-32500, "API token expired.", "permission_denied"),
        (-32500, 'No permissions to call "problem.get".', "permission_denied"),
        (-32500, "No permissions to referred object or it does not exist!", "not_found"),
        (-32602, 'Invalid parameter "/limit": value must be one of 1-2147483647.', "invalid_input"),
        (-32601, 'Incorrect method "host.list".', "invalid_input"),
        (-32500, "System error occurred. Please contact Zabbix administrator.", "internal"),
    ],
)
def test_rpc_errors_map_to_d64(code, data, expected):
    assert client.rpc_code(code, data) == expected


def test_http_errors():
    ctx = Ctx([])
    ctx.run = lambda argv, timeout=None, check=None: subprocess.CompletedProcess(argv, 0, "<html>Not Found</html>\n404", "")
    with pytest.raises(RwError) as exc:
        client.call(ctx, "host.get", {})
    assert exc.value.code == "not_found" and "apiPath" in str(exc.value)
    ctx.run = lambda argv, timeout=None, check=None: subprocess.CompletedProcess(argv, 7, "", "curl: (7) Failed to connect")
    with pytest.raises(RwError) as exc:
        client.call(ctx, "host.get", {})
    assert exc.value.code == "unreachable"
    ctx.run = lambda argv, timeout=None, check=None: subprocess.CompletedProcess(argv, 0, "<html>login</html>\n200", "")
    with pytest.raises(RwError) as exc:
        client.call(ctx, "host.get", {})
    assert exc.value.code == "internal"


# --- check -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rules,method,allowed",
    [
        ({"api.access": "1", "api.mode": "0", "api": []}, "problem.get", True),
        ({"api.access": "0", "api.mode": "0", "api": []}, "problem.get", False),
        ({"api.access": "1", "api.mode": "1", "api": ["*.get"]}, "problem.get", True),
        ({"api.access": "1", "api.mode": "1", "api": ["*.get"]}, "event.acknowledge", False),
        ({"api.access": "1", "api.mode": "1", "api": ["host.*"]}, "host.get", True),
        ({"api.access": "1", "api.mode": "0", "api": ["history.get"]}, "history.get", False),
        ({"api.access": "1", "api.mode": "0", "api": ["*"]}, "trend.get", False),
        ({"api.access": "1", "api.mode": "0", "api": ["host.create"]}, "Host.Get", True),
    ],
)
def test_role_allows(rules, method, allowed):
    assert check.role_allows(rules, method)[0] is allowed


def test_check_lookup_uses_the_role():
    user = {"userid": "7", "username": "runwhen", "roleid": "5", "type": 1}
    role = [{"roleid": "5", "name": "runwhen-read", "type": "1",
             "rules": {"api.access": "1", "api.mode": "1", "api": ["*.get"]}}]
    ctx = Ctx(["6.4.18", user, role])
    out = check.check(ctx, [{"method": "problem.get"}, {"method": "event.acknowledge"}, {"method": "auditlog.get"},
                            {"method": "apiinfo.version"}, {"table": "incident"}])
    verdicts = [r["verdict"] for r in out["access"]["rules"]]
    assert verdicts == ["granted", "denied", "unverified", "granted", "unverified"]
    assert out["identity"]["source"] == "lookup" and out["identity"]["role"] == "runwhen-read"
    assert [m for m, _ in ctx.methods] == ["apiinfo.version", "user.checkAuthentication", "role.get"]


def test_check_falls_back_to_probes():
    ctx = Ctx([
        "6.4.18",
        rpc_error(-32602, "Invalid params.", "Not authorized."),       # lookup refused (a proxy, an old server)
        [{"eventid": "1"}],                                              # problem.get
        rpc_error(-32500, "Application error.", 'No permissions to call "history.get".'),
    ])
    out = check.check(ctx, [{"method": "problem.get"}, {"method": "history.get"}, {"method": "sla.get"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "denied", "unverified"]
    assert out["identity"]["source"] == "probe" and out["identity"]["probed"] == ["problem.get"]


def test_check_fails_on_a_credential_zabbix_refuses():
    ctx = Ctx([
        "6.0.25",
        rpc_error(-32602, "Invalid params.", "Not authorized."),
        rpc_error(-32602, "Invalid params.", "Not authorized."),
    ])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [{"method": "problem.get"}])
    assert exc.value.code == "permission_denied" and "6.4" in str(exc.value)


def test_check_no_rules_good_credential_probes_the_default():
    user = {"userid": "7", "username": "runwhen", "roleid": "5", "type": 1}
    role = [{"roleid": "5", "name": "runwhen-read", "rules": {"api.access": "1", "api.mode": "0", "api": []}}]
    ctx = Ctx(["6.4.18", user, role])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert [m for m, _ in ctx.methods] == ["apiinfo.version", "user.checkAuthentication", "role.get"]
    ctx = Ctx(["6.4.18", rpc_error(-32602, "Invalid params.", "Not authorized."), [{"eventid": "1"}]])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == [] and out["identity"]["probed"] == ["problem.get"]
    assert [m for m, _ in ctx.methods][-1] == "problem.get"


def test_check_no_rules_bad_credential_is_denied():
    ctx = Ctx([
        "6.4.18",
        rpc_error(-32602, "Invalid params.", "Not authorized."),
        rpc_error(-32602, "Invalid params.", "Not authorized."),
    ])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert [m for m, _ in ctx.methods][-1] == "problem.get"


def test_check_no_rules_lookup_failed_and_probe_errors_is_not_proven():
    ctx = Ctx([
        "6.4.18",
        rpc_error(-32602, "Invalid params.", "Not authorized."),
        rpc_error(-32500, "Application error.", "SQL statement execution has failed."),
    ])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "internal"
    assert "SQL statement execution has failed" in str(exc.value)
    assert [m for m, _ in ctx.methods][-1] == "problem.get"


def test_check_with_rule_lookup_failed_and_probe_errors_is_unverified():
    ctx = Ctx([
        "6.4.18",
        rpc_error(-32602, "Invalid params.", "Not authorized."),
        rpc_error(-32500, "Application error.", "SQL statement execution has failed."),
    ])
    out = check.check(ctx, [{"method": "problem.get"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["unverified"]


def test_check_no_rules_user_known_but_probe_errors_is_still_ok():
    user = {"userid": "7", "username": "runwhen", "roleid": "5", "type": 1}
    ctx = Ctx([
        "6.4.18",
        user,
        rpc_error(-32500, "Application error.", "role.get is not available."),   # role unreadable
        rpc_error(-32500, "Application error.", "SQL statement execution has failed."),
    ])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == [] and out["identity"]["userid"] == "7"


# --- explore ---------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["user.get", "token.get", "host.create", "usermacro.get", "mediatype.get", "host"])
def test_explore_denies(method):
    with pytest.raises(RwError) as exc:
        explore.normalize(method)
    assert exc.value.code == "invalid_input"


def test_explore_masks_secrets_and_bounds():
    masked = explore.mask([{"hostid": "1", "ipmi_password": "s3cret", "interfaces": [{"details": {"community": "public"}}]}])
    assert masked[0]["ipmi_password"] == explore.MASK and masked[0]["interfaces"][0]["details"]["community"] == explore.MASK
    params, added = explore.clean_params("event.get", {"output": ["eventid"]})
    assert params["limit"] == explore.DEFAULT_LIMIT and added
    assert explore.clean_params("apiinfo.version", {}) == ([], False)
    result, omitted = explore.bound([{"x": "y" * 100}] * 100, 2000)
    assert omitted and len(json.dumps(result)) <= 2000


# --- problems --------------------------------------------------------------------------------


def problem_row(eid, severity="4", r_eventid="0", r_clock="0", ack="0", acks="0", clock="1796880233"):
    return {"eventid": eid, "objectid": "23001", "clock": clock, "r_eventid": r_eventid, "r_clock": r_clock,
            "name": f"problem {eid}", "severity": severity, "acknowledged": ack, "suppressed": "0", "opdata": "",
            "tags": [{"tag": "component", "value": "cpu"}], "acknowledges": acks}


TRIGGERS = [{"triggerid": "23001", "hosts": [{"hostid": "10501", "host": "ukapp01", "name": "ukapp01"}]}]
GROUPS = [{"hostid": "10501", "hostgroups": [{"groupid": "118", "name": "Windows servers"}]}]


def test_poll_first_run_emits_nothing():
    ctx = Ctx([[problem_row("8812001")]])
    events, cursor = problems.poll(ctx, "", {}, 100)
    assert events == []
    assert json.loads(cursor) == {"v": 1, "at": NOW_S, "max": 8812001, "open": {"8812001": "4|0|0|0"}}


def test_poll_created_updated_closed_deleted():
    cursor = json.dumps({"v": 1, "at": NOW_S - 60, "max": 8812001,
                         "open": {"8812001": "4|0|0|0", "8811001": "3|0|0|0", "8810001": "2|0|0|0", "8809001": "2|0|0|0"}})
    rows = [
        problem_row("8812003", severity="5"),                                      # new
        problem_row("8812001", ack="1", acks="1"),                                  # acknowledged
        problem_row("8811001", severity="3", r_eventid="8812002", r_clock="1796882200"),   # resolved
    ]
    gone = [{"eventid": "8810001", "objectid": "23001", "clock": "1796870000", "value": "1", "r_eventid": "8810002",
             "name": "old", "severity": "2", "hosts": TRIGGERS[0]["hosts"]}]
    ctx = Ctx([rows, gone, TRIGGERS, GROUPS])
    events, next_cursor = problems.poll(ctx, cursor, {}, 100)
    kinds = {(e["subject"]["key"], e["kind"]) for e in events}
    assert kinds == {("8812003", "created"), ("8812001", "updated"), ("8811001", "closed"),
                     ("8810001", "closed"), ("8809001", "deleted")}
    created = next(e for e in events if e["kind"] == "created")
    assert created["match"] == {"host": ["ukapp01"], "hostGroup": ["Windows servers"], "tag": ["component:cpu"],
                                "severity": "Disaster"}
    assert json.loads(next_cursor)["open"] == {"8812003": "5|0|0|0", "8812001": "4|1|0|1"}
    assert [e["version"] for e in events] == sorted(e["version"] for e in events)


def test_poll_keeps_a_known_problem_that_is_still_open():
    cursor = json.dumps({"v": 1, "at": NOW_S - 60, "max": 8812001, "open": {"8800001": "4|0|0|0"}})
    still = [{"eventid": "8800001", "objectid": "23001", "clock": "1796870000", "value": "1", "r_eventid": "0",
              "name": "old", "severity": "4"}]
    ctx = Ctx([[], still])
    events, next_cursor = problems.poll(ctx, cursor, {"severity": ["High", "Disaster", "bogus"]}, 100)
    assert events == [] and json.loads(next_cursor)["open"] == {"8800001": "4|0|0|0"}
    assert ctx.methods[0][1]["severities"] == [4, 5]


def test_bad_cursor():
    with pytest.raises(RwError) as exc:
        problems.parse_cursor('{"v":2}')
    assert exc.value.code == "invalid_input"


def test_acknowledge_actions_are_decoded():
    acks = problems.acknowledges([{"clock": "1796880300", "userid": "7", "username": "ops", "action": "14",
                                   "message": "looking", "old_severity": "3", "new_severity": "4"}])
    assert acks[0]["actions"] == ["acknowledge", "message", "change severity"]
    assert acks[0]["newSeverity"] == "High"


def test_host_compact():
    row = {"hostid": "10501", "host": "ukapp01", "name": "UK app 01", "status": "1", "maintenance_status": "1",
           "flags": "4", "interfaces": [{"type": "1", "main": "1", "ip": "198.51.100.21", "available": "2"}],
           "hostgroups": [{"groupid": "118", "name": "Windows servers"}], "tags": [{"tag": "env", "value": "prod"}]}
    out = hosts.compact(row)
    assert out["status"] == "unmonitored" and out["inMaintenance"] and out["discovered"]
    assert out["availability"] == "unavailable" and out["hostGroupIds"] == ["118"] and out["tagStrings"] == ["env:prod"]


# --- auth scripts ----------------------------------------------------------------------------


def _ref(tmp_path, **keys):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in keys.items():
        (ref / key).write_text(value + "\n")
    return str(ref)


def test_token_auth_writes_the_environment(tmp_path):
    out = tmp_path / "out.env"
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, token=TOKEN), "RW_AUTH_INPUT_FRONTEND_URL": "https://zabbix.example.com/",
           "RW_AUTH_INPUT_API_PATH": "/zabbix/api_jsonrpc.php", "RW_AUTH_OUT_ENV": str(out)}
    assert token_auth.main(env) == 0
    assert out.read_text() == (
        f"ZABBIX_URL=https://zabbix.example.com/zabbix/api_jsonrpc.php\nZABBIX_AUTH={TOKEN}\nZABBIX_AUTH_TYPE=token\n"
    )


@pytest.mark.parametrize(
    "url,path,token",
    [("https://zabbix.example.com/zabbix", "", TOKEN), ("https://zabbix.example.com", "/zabbix/", TOKEN),
     ("https://zabbix.example.com", "", "a-session-id-not-a-token")],
)
def test_token_auth_refuses(tmp_path, url, path, token):
    err = tmp_path / "err.json"
    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, token=token), "RW_AUTH_INPUT_FRONTEND_URL": url,
           "RW_AUTH_INPUT_API_PATH": path, "RW_AUTH_OUT_ENV": str(tmp_path / "out.env"), "RW_AUTH_OUT_ERROR": str(err)}
    assert token_auth.main(env) == 1
    message = json.loads(err.read_text())
    assert message["code"] == "invalid_input" and token not in message["message"]


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_password_auth_logs_in(tmp_path):
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data)
        return _Response(json.dumps({"jsonrpc": "2.0", "result": "0424bd59b807674191e7d77572075f33", "id": 1}).encode())

    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, user="svc-runwhen", password="p@ss word"),
           "RW_AUTH_INPUT_FRONTEND_URL": "http://zabbix-emea-212.localhost:8012"}
    pairs = password_auth.build(env, opener)
    assert seen["url"] == "http://zabbix-emea-212.localhost:8012/api_jsonrpc.php"
    assert seen["body"]["params"] == {"username": "svc-runwhen", "password": "p@ss word"}
    assert pairs[1:] == [("ZABBIX_AUTH", "0424bd59b807674191e7d77572075f33"), ("ZABBIX_AUTH_TYPE", "sessionid")]


def test_password_auth_refused(tmp_path):
    def opener(request, timeout=None):
        return _Response(json.dumps({"jsonrpc": "2.0", "error": {
            "code": -32500, "message": "Application error.",
            "data": "Incorrect user name or password or account is temporarily blocked."}, "id": 1}).encode())

    env = {"RW_AUTH_REF_DIR": _ref(tmp_path, user="svc-runwhen", password="wrong"),
           "RW_AUTH_INPUT_FRONTEND_URL": "https://zabbix.example.com"}
    with pytest.raises(password_auth.AuthError) as exc:
        password_auth.build(env, opener)
    assert exc.value.code == "permission_denied" and "wrong" not in exc.value.message

    def unreachable(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    with pytest.raises(password_auth.AuthError) as exc:
        password_auth.build(env, unreachable)
    assert exc.value.code == "unreachable"


def test_every_lib_copy_matches():
    copies = sorted(p for p in ROOT.glob("*/*/lib/zabbix_base") if p != PACKAGE)
    assert len(copies) == 6
    for copy in copies:
        for source in PACKAGE.glob("*.py"):
            assert (copy / source.name).read_text() == source.read_text(), f"{copy}/{source.name} differs"
