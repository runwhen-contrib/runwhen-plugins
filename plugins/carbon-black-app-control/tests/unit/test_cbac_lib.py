"""Pure parts of cbac_base and the auth script, with the real SDK's RwError."""

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/carbon-black-app-control/lib/cbac_base"
SPEC = importlib.util.spec_from_file_location("cbac_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)])
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("cbac_unit.util")
client = importlib.import_module("cbac_unit.client")
check = importlib.import_module("cbac_unit.check")
events = importlib.import_module("cbac_unit.events")
explore = importlib.import_module("cbac_unit.explore")
computers = importlib.import_module("cbac_unit.computers")
discovery = importlib.import_module("cbac_unit.discovery")

AUTH_SPEC = importlib.util.spec_from_file_location("cbac_auth", ROOT / "connectors/carbon-black-app-control/auth/api_token.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 6, 0, 0, tzinfo=timezone.utc)
LIBS = [
    ROOT / "discovery/carbon-black-app-control/lib/cbac_base",
    ROOT / "events/carbon-black-app-control-computer/lib/cbac_base",
    ROOT / "skills/carbon-black-app-control-computers/lib/cbac_base",
    ROOT / "skills/carbon-black-app-control-policies/lib/cbac_base",
    ROOT / "skills/carbon-black-app-control-explore/lib/cbac_base",
]


class Ctx:
    """Answers each curl call with the next (status, body) and records the URL templates."""

    def __init__(self, answers, resource=None):
        self.answers = list(answers)
        self.urls = []
        self.errors = []
        self.resource = resource

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, scope))

    def run(self, argv, timeout=None, check=None):
        self.urls.append(argv[argv.index("--expand-url") + 1].replace("{{CBAC_SERVER_URL:trim}}/api/bit9platform/v1/", ""))
        status, body = self.answers.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, f"{text}\n{status}", "")


def computer(cid, name, connected=True, deleted=False, uninstalled=False, poll="2026-12-10T05:59:52Z", policy=12):
    return {"id": cid, "name": name, "policyId": policy, "policyName": "Prod High", "connected": connected,
            "deleted": deleted, "uninstalled": uninstalled, "lastPollDate": poll, "enforcementLevel": 20,
            "disconnectedEnforcementLevel": 20, "computerTag": "", "daysOffline": 0}


# ------------------------------------------------------------------------------------ copies


def test_every_lib_copy_matches_the_connector():
    for lib in LIBS:
        for source in PACKAGE.glob("*.py"):
            assert (lib / source.name).read_text() == source.read_text(), f"{lib}/{source.name} differs"


# ------------------------------------------------------------------------------------ util


def test_iso_normalizes_app_control_times():
    assert util.iso("2026-12-10T05:40:52Z") == "2026-12-10T05:40:52.000Z"
    assert util.iso("2026-12-10T05:40:52.1234567Z") == "2026-12-10T05:40:52.123Z"
    assert util.iso("2026-12-10 05:40:52") == "2026-12-10T05:40:52.000Z"
    assert util.iso("2026-12-10T07:40:52+02:00") == "2026-12-10T05:40:52.000Z"
    assert util.iso(None) is None and util.iso("") is None and util.iso("soon") is None


def test_enforcement_labels():
    assert util.enforcement(20) == "High (Block Unapproved)"
    assert util.enforcement(80) == "None (Disabled)"
    assert util.enforcement(99) == "Level 99"
    assert util.enforcement(None) is None and util.enforcement(True) is None


def test_escape_and_name_conditions():
    assert util.escape("a\\b|c*") == "a\\\\b\\|c\\*"
    assert util.name_conditions("usapp*") == "name:usapp*|*\\\\usapp*"
    assert util.name_conditions("US-DC\\USAPP01") == "name:US-DC\\\\USAPP01"
    assert util.name_conditions("") is None


def test_condition_and_sort():
    assert util.condition(" daysOffline>7 ") == "daysOffline>7"
    assert util.condition("enforcementLevel:60|80") == "enforcementLevel:60|80"
    with pytest.raises(RwError) as exc:
        util.condition("connected")
    assert exc.value.code == "invalid_input"
    assert util.sort_spec("lastPollDate desc", "name ASC") == "lastPollDate DESC"
    assert util.sort_spec("", "name ASC") == "name ASC"
    with pytest.raises(RwError):
        util.sort_spec("name; drop", "name ASC")


def test_tristate():
    assert util.tristate("", "c") == "" and util.tristate("false", "c") is False and util.tristate(True, "c") is True
    with pytest.raises(RwError):
        util.tristate("sometimes", "c")


# ------------------------------------------------------------------------------------ client


def test_url_for_encodes_repeated_q_and_never_leaks_braces():
    url = client.url_for("computer", [("q", "connected:false"), ("q", "name:{{x}}"), ("limit", 5), ("sort", "")])
    assert url == "{{CBAC_SERVER_URL:trim}}/api/bit9platform/v1/computer?q=connected%3Afalse&q=name%3A%7B%7Bx%7D%7D&limit=5"


def test_argv_keeps_the_token_out_and_insecure_is_opt_in(monkeypatch):
    argv = client.argv_for("policy", None, insecure=False)
    assert "--insecure" not in argv and "X-Auth-Token: {{CBAC_API_TOKEN:trim}}" in argv
    monkeypatch.setenv("CBAC_VERIFY_TLS", "false")
    assert "--insecure" in client.argv_for("policy")
    monkeypatch.setenv("CBAC_VERIFY_TLS", "true")
    assert "--insecure" not in client.argv_for("policy")


@pytest.mark.parametrize(
    "status,body,code",
    [
        (503, "Service Unavailable", "unreachable"),
        (401, {"message": "Unauthorized"}, "permission_denied"),
        (404, "", "not_found"),
        (400, {"message": "Invalid limit or offset"}, "invalid_input"),
        (429, "", "rate_limited"),
        (200, "<html>", "internal"),
    ],
)
def test_get_maps_http_errors(status, body, code):
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(status, body)]), "computer")
    assert exc.value.code == code
    if status != 200:
        assert client.status_of(exc.value) == status


def test_get_maps_curl_failures():
    class Failing(Ctx):
        def __init__(self, rc, stderr):
            super().__init__([])
            self.rc, self.stderr = rc, stderr

        def run(self, argv, timeout=None, check=None):
            return subprocess.CompletedProcess(argv, self.rc, "", self.stderr)

    with pytest.raises(RwError) as exc:
        client.get(Failing(2, "curl: variable expansion failure"), "computer")
    assert exc.value.code == "permission_denied"
    with pytest.raises(RwError) as exc:
        client.get(Failing(7, "curl: (7) Failed to connect"), "computer")
    assert exc.value.code == "unreachable"


def test_collect_pages_by_offset_and_reports_more():
    ctx = Ctx([(200, [{"id": 1}, {"id": 2}]), (200, [{"id": 3}])])
    items, more = client.collect(ctx, "computer", ["deleted:false"], "id ASC", 2, 10)
    assert [i["id"] for i in items] == [1, 2, 3] and more is False
    assert ctx.urls[1].endswith("limit=2&offset=2")
    ctx = Ctx([(200, [{"id": 1}, {"id": 2}])])
    items, more = client.collect(ctx, "computer", [], "id ASC", 500, 2)
    assert len(items) == 2 and more is True


# ------------------------------------------------------------------------------------ check


def test_parse_flags():
    assert check.parse_flags("0x0000000000000081") == 0x81
    assert check.parse_flags("20081") == 0x20081
    assert check.parse_flags(17) == 17
    assert check.parse_flags("zz") is None and check.parse_flags(True) is None


def test_lookup_grants_partial_and_denied():
    rules = [{"permission": "View computers"}, {"permission": "view  EVENTS"}, {"permission": "View policies"},
             {"permission": "Manage computers"}]
    out = check.lookup_verdicts(rules, {0: 0x1, 14: 0x20000, 15: 0x20001}, "user x")
    assert [e["verdict"] for e in out] == ["granted", "partial", "denied", "unverified"]
    assert out[1]["scope"] == ["policy:14", "policy:15"]
    assert out[1]["rule"] == {"permission": "view  EVENTS"}


def test_check_fails_when_every_probe_is_refused_without_a_proven_token():
    ctx = Ctx([(401, ""), (401, ""), (401, "")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [{"permission": "View computers"}, {"permission": "View policies"}])
    assert exc.value.code == "permission_denied"
    assert ctx.urls == ["whoAmI", "computer?limit=1", "policy?limit=1"]


def test_check_probe_denies_once_whoami_proved_the_token():
    ctx = Ctx([(200, [{"id": 5, "name": "svc", "userGroupIds": "3,4", "passwordHash": "x"}]), (403, ""), (401, "")])
    result = check.check(ctx, [{"permission": "View computers"}])
    assert result["access"]["rules"][0]["verdict"] == "denied"
    assert result["identity"] == {"source": "probe", "userId": 5, "userName": "svc", "userGroupIds": ["3", "4"], "permissions": []}


def test_check_probe_404_is_unverified_and_default_probe_runs():
    ctx = Ctx([(404, ""), (200, [{"id": 1}])])
    result = check.check(ctx, [{"table": "incident"}])
    assert result["access"]["rules"][0]["verdict"] == "unverified"
    assert ctx.urls == ["whoAmI", "computer?limit=1"]


def test_check_no_rules_good_token_is_ok_and_contacts_app_control():
    ctx = Ctx([(200, [{"id": 5, "name": "svc", "userGroupIds": "3", "passwordHash": "x"}]), (200, [{"id": 1}])])
    result = check.check(ctx, [])
    assert result["access"]["rules"] == []
    assert ctx.urls[0] == "whoAmI"


def test_check_no_rules_bad_token_is_permission_denied():
    ctx = Ctx([(401, ""), (401, "")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert ctx.urls == ["whoAmI", "computer?limit=1"]


def test_check_no_rules_unproven_token_and_default_probe_404_is_not_found():
    ctx = Ctx([(404, ""), (404, "")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "not_found"
    assert ctx.urls == ["whoAmI", "computer?limit=1"]


def test_check_no_rules_whoami_404_but_default_probe_200_is_ok():
    ctx = Ctx([(404, ""), (200, [{"id": 1}])])
    result = check.check(ctx, [])
    assert result["access"]["rules"] == []
    assert ctx.urls == ["whoAmI", "computer?limit=1"]


def test_check_rejects_bad_rules():
    with pytest.raises(RwError):
        check.check(Ctx([]), [{}])


# ------------------------------------------------------------------------------------ events


def test_pushdown_escapes_values():
    assert events.pushdown({"policy": ["A", "B|C"], "computerTag": "web", "other": ["x"]}) == [
        "policyName:A|B\\|C", "computerTag:web"]
    assert events.pushdown(None) == []


def test_first_poll_seeds_and_emits_nothing():
    ctx = Ctx([(200, [computer(7, "D\\A", connected=False)])])
    out, cursor = events.poll(ctx, "", {}, 100)
    assert out == [] and json.loads(cursor)["down"] == [7]


def test_poll_created_closed_deleted_and_still_down():
    cursor = events.make_cursor(1, [1, 2, 3, 4])
    ctx = Ctx([
        (200, [computer(1, "D\\ONE", connected=False), computer(9, "D\\NINE", connected=False, poll="2026-12-10T05:58:00Z")]),
        (200, [computer(2, "D\\TWO", connected=True, poll="2026-12-10T05:59:59Z"),
               computer(3, "D\\THREE", connected=False, policy=99)]),
    ])
    out, nxt = events.poll(ctx, cursor, {"policy": ["Prod High"]}, 100)
    kinds = {(e["subject"]["key"], e["kind"]) for e in out}
    assert kinds == {("9", "created"), ("2", "closed"), ("4", "deleted")}
    assert [e["version"] for e in out] == sorted(e["version"] for e in out)
    assert json.loads(nxt)["down"] == [1, 3, 9]
    assert ctx.urls[1] == "computer?q=id%3A2%7C3%7C4&limit=3"
    created = next(e for e in out if e["kind"] == "created")
    assert created["version"] == "2026-12-10T05:58:00.000Z" and created["match"]["domain"] == "D"
    closed = next(e for e in out if e["kind"] == "closed")
    assert closed["subject"]["state"] == "connected" and closed["version"] == "2026-12-10T05:59:59.000Z"


def test_poll_closed_by_offline_delete_uses_poll_time():
    ctx = Ctx([(200, []), (200, [computer(5, "D\\FIVE", connected=False, deleted=True, poll="2026-12-01T00:00:00Z")])])
    out, _ = events.poll(ctx, events.make_cursor(1, [5]), {}, 100)
    assert out[0]["kind"] == "closed" and out[0]["version"] == "2026-12-10T06:00:00.000Z"


def test_poll_cut_short_keeps_unread_ids():
    ctx = Ctx([(200, [computer(1, "D\\A", connected=False), computer(2, "D\\B", connected=False)])])
    out, nxt = events.poll(ctx, events.make_cursor(1, [1, 50]), {}, 2)
    assert [e["subject"]["key"] for e in out] == ["2"]
    assert json.loads(nxt)["down"] == [1, 2, 50]


def test_poll_caps_events_and_remembers_the_rest():
    rows = [computer(i, f"D\\H{i}", connected=False) for i in range(1, 503)]
    ctx = Ctx([(200, rows[:500]), (200, rows[500:])])
    out, nxt = events.poll(ctx, events.make_cursor(1, []), {}, 5000)
    assert len(out) == 500
    assert len(json.loads(nxt)["down"]) == 500


def test_invalid_cursor():
    with pytest.raises(RwError) as exc:
        events.poll(Ctx([]), '{"v":2,"at":1}', {}, 10)
    assert exc.value.code == "invalid_input"


# ------------------------------------------------------------------------------------ explore


@pytest.mark.parametrize("path", ["whoAmI", "user", "serverConfig", "connector/1", "computer/../user", "fileUpload/3"])
def test_explore_denies_secret_objects(path):
    with pytest.raises(RwError):
        explore.normalize(path)


def test_explore_allows_reads_and_strips_prefix():
    assert explore.normalize("/api/bit9platform/v1/event/123") == "event/123"
    assert explore.normalize("computer/") == "computer"


def test_explore_params():
    assert explore.clean_params({"q": ["a:1", "b>2"], "sort": "id DESC"}) == [
        ("q", "a:1"), ("q", "b>2"), ("sort", "id DESC"), ("limit", "100")]
    assert explore.clean_params({}, collection=False) == []
    assert explore.clean_params({"limit": -1}) == [("limit", "-1")]
    for bad in ({"limit": 0}, {"limit": 5000}, {"token": "x"}, {"sort": ["a", "b"]}):
        with pytest.raises(RwError):
            explore.clean_params(bad)


def test_explore_bound_cuts_lists():
    doc, omitted = explore.bound([{"x": "y" * 100}] * 50, 2000)
    assert len(doc) < 50 and omitted["items"] == 50 - len(doc)


# ------------------------------------------------------------------------------------ computers, discovery


def test_list_conditions():
    assert computers.conditions("false", "12", "usapp*", ["daysOffline>1"]) == [
        "connected:false", "policyId:12", "name:usapp*|*\\\\usapp*", "daysOffline>1", "deleted:false"]
    assert computers.conditions("", "Prod|High", "", [], include_deleted=True) == ["policyName:Prod\\|High"]


def test_find_by_name_prefers_live_and_refuses_ambiguity():
    rows = [computer(1, "D\\SQL1", deleted=True), computer(2, "D\\SQL1"), computer(3, "D\\XSQL1")]
    assert computers.find_by_name(Ctx([(200, rows)]), "sql1")["id"] == 2
    with pytest.raises(RwError) as exc:
        computers.find_by_name(Ctx([(200, [computer(1, "A\\SQL1"), computer(2, "B\\SQL1")])]), "SQL1")
    assert exc.value.code == "invalid_input"
    assert computers.find_by_name(Ctx([(200, [computer(1, "A\\SQL1"), computer(2, "B\\SQL1")])]), "B\\sql1")["id"] == 2
    with pytest.raises(RwError) as exc:
        computers.find_by_name(Ctx([(200, [])]), "nope")
    assert exc.value.code == "not_found"


def test_computer_document_has_policy_ref_and_no_churning_fields():
    doc = discovery.computer_document(dict(computer(1, "D\\H"), clVersion=3000, agentQueueSize=5))
    assert doc["policyRef"] == "12" and "lastPollDate" not in doc and "clVersion" not in doc


def test_discovery_fails_when_every_read_is_refused():
    ctx = Ctx([(401, ""), (401, "")], resource={"type": "carbon-black-app-control/connection", "path": "carbon-black-app-control/connections/x"})
    with pytest.raises(RwError) as exc:
        discovery.discover(ctx, "", 100)
    assert exc.value.code == "permission_denied"


# ------------------------------------------------------------------------------------ auth script


def _env(tmp_path, token="0A1B2C3D-0000-4000-8000-ABCDEF012345\n", url="https://appcontrol.example.com/", verify=None):
    ref = tmp_path / "ref"
    ref.mkdir()
    if token is not None:
        (ref / "apiToken").write_text(token)
    env = {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_INPUT_SERVER_URL": url,
           "RW_AUTH_OUT_ENV": str(tmp_path / "out.env"), "RW_AUTH_OUT_ERROR": str(tmp_path / "err.json")}
    if verify is not None:
        env["RW_AUTH_INPUT_VERIFY_TLS"] = verify
    return env


def test_auth_writes_the_environment(tmp_path):
    env = _env(tmp_path, verify="false")
    assert auth.main(env) == 0
    lines = (tmp_path / "out.env").read_text().splitlines()
    assert lines == ["CBAC_SERVER_URL=https://appcontrol.example.com",
                     "CBAC_API_TOKEN=0A1B2C3D-0000-4000-8000-ABCDEF012345", "CBAC_VERIFY_TLS=false"]


@pytest.mark.parametrize("kwargs", [{"url": "https://appcontrol.example.com/api/bit9platform/v1"}, {"token": None},
                                    {"token": "two words"}, {"verify": "maybe"}, {"url": ""}])
def test_auth_refuses_bad_input_without_echoing_the_token(tmp_path, kwargs):
    env = _env(tmp_path, **kwargs)
    assert auth.main(env) == 1
    error = json.loads((tmp_path / "err.json").read_text())
    assert error["code"] == "invalid_input" and "0A1B2C3D" not in error["message"] and "words" not in error["message"]
