"""Pure parts of alertmanager_base and the auth scripts, with the real SDK's RwError."""

import filecmp
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/alertmanager/lib/alertmanager_base"
SPEC = importlib.util.spec_from_file_location(
    "alertmanager_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("alertmanager_unit.util")
client = importlib.import_module("alertmanager_unit.client")
check = importlib.import_module("alertmanager_unit.check")
alerts = importlib.import_module("alertmanager_unit.alerts")
silences = importlib.import_module("alertmanager_unit.silences")
status = importlib.import_module("alertmanager_unit.status")
events = importlib.import_module("alertmanager_unit.events")
explore = importlib.import_module("alertmanager_unit.explore")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


basic = _load("am_auth_basic", ROOT / "connectors/alertmanager/auth/basic.py")
bearer = _load("am_auth_bearer", ROOT / "connectors/alertmanager/auth/bearer_token.py")
none = _load("am_auth_none", ROOT / "connectors/alertmanager/auth/none.py")

NOW = datetime(2026, 12, 14, 23, 30, 0, tzinfo=timezone.utc)


class Ctx:
    """Answers each curl call with the next (status, body) and records the URL templates."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []
        self.errors = []

    def now(self):
        return NOW

    def error(self, code, message, scope=None):
        self.errors.append((code, scope))

    def run(self, argv, timeout=None, check=None):
        self.urls.append(argv[argv.index("--expand-url") + 1])
        code, body = self.answers.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, text + f"\n{code}", "")


def alert(fp, name="GPUXidError", state="active", starts="2026-12-14T23:00:00.000Z", **labels):
    return {"fingerprint": fp, "labels": {"alertname": name, "severity": "critical", **labels},
            "annotations": {"summary": f"{name} on x"}, "startsAt": starts, "endsAt": "2026-12-14T23:34:00.000Z",
            "updatedAt": starts, "receivers": [{"name": "servicenow-webhook"}],
            "status": {"state": state, "silencedBy": [], "inhibitedBy": []}, "generatorURL": "http://p/graph"}


def test_every_folder_has_the_same_lib():
    copies = [p for p in ROOT.glob("*/*/lib/alertmanager_base") if p != PACKAGE]
    assert len(copies) == 5
    for copy in copies:
        cmp = filecmp.dircmp(PACKAGE, copy, ignore=["__pycache__"])
        assert not cmp.left_only and not cmp.right_only and not cmp.diff_files, copy


def test_every_script_has_the_rw_compat_block():
    for script in ROOT.glob("*/*/scripts/*.py"):
        assert script.read_text().startswith("# rw-compat:"), script


@pytest.mark.parametrize("text,want", [
    ('alertname="GPUXidError"', ['alertname="GPUXidError"']),
    ('{severity=~"critical|warning", node="osl1-r07-gpu03"}', ['severity=~"critical|warning"', 'node="osl1-r07-gpu03"']),
    ("job!=node, team=gpu", ['job!="node"', 'team="gpu"']),
    ('a="x,y"', ['a="x,y"']),
    ("", []),
])
def test_matchers(text, want):
    assert util.matchers(text) == want


def test_matchers_refuse_junk():
    with pytest.raises(RwError):
        util.matchers("not a matcher")


@pytest.mark.parametrize("code,body,want", [
    (401, "Unauthorized\n", "permission_denied"),
    (404, "", "not_found"),
    (400, '"bad matcher format: x"', "invalid_input"),
    (500, '"internal"', "unreachable"),
])
def test_client_error_codes(code, body, want):
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(code, body)]), "alerts")
    assert exc.value.code == want


def test_check_grants_and_marks_unknown():
    ctx = Ctx([(200, {"cluster": {"status": "ready", "peers": [{}]}, "versionInfo": {"version": "0.28.1"},
                      "uptime": "2026-12-01T00:00:00Z"}), (200, [])])
    out = check.check(ctx, [{"api": "status"}, {"api": "alerts"}, {"scope": "x"}])
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "granted", "unverified"]
    assert out["server"]["version"] == "0.28.1" and out["server"]["clusterPeers"] == 1
    assert "filter=alertname%3D%22runwhen-check-none%22" in ctx.urls[1]


def test_check_all_refused_is_a_bad_credential():
    with pytest.raises(RwError) as exc:
        check.check(Ctx([(401, "Unauthorized\n")]), [{"api": "status"}])
    assert exc.value.code == "permission_denied"


def test_check_no_rules_good_credential_probes_status():
    ctx = Ctx([(200, {"versionInfo": {"version": "0.28.1"}})])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert len(ctx.urls) == 1 and "/api/v2/status" in ctx.urls[0]


def test_check_no_rules_bad_credential_is_denied():
    ctx = Ctx([(401, "Unauthorized\n")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert len(ctx.urls) == 1


def test_check_no_rules_default_probe_404_is_not_found():
    ctx = Ctx([(404, "404 page not found"), (404, "404 page not found")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "not_found"
    assert not (exc.value.details or {}).get("status")
    assert len(ctx.urls) == 2 and "/api/v2/status" in ctx.urls[0] and "/api/v2/alerts" in ctx.urls[1]


def test_check_no_rules_status_404_alerts_ok_is_ok():
    ctx = Ctx([(404, "404 page not found"), (200, [])])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert len(ctx.urls) == 2 and "/api/v2/alerts" in ctx.urls[1]
    assert "filter=alertname%3D%22runwhen-check-none%22" in ctx.urls[1]


def test_check_no_rules_status_404_alerts_401_is_permission_denied():
    ctx = Ctx([(404, "404 page not found"), (401, "Unauthorized\n")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert len(ctx.urls) == 2


def test_check_no_rules_status_405_alerts_405_is_not_found():
    ctx = Ctx([(405, "method not allowed"), (405, "method not allowed")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "not_found"
    assert len(ctx.urls) == 2


def test_list_alerts_order_and_params():
    ctx = Ctx([(200, [alert("a", state="suppressed"), alert("b", name="X")])])
    out = alerts.list_alerts(ctx, 'alertname="X"', "", True, False, True, True, 10)
    assert [a["fingerprint"] for a in out["items"]] == ["b", "a"]
    assert out["byState"] == {"active": 1, "suppressed": 1}
    assert "silenced=false" in ctx.urls[0] and "filter=alertname%3D%22X%22" in ctx.urls[0]


def test_list_groups():
    body = [{"labels": {"alertname": "A"}, "receiver": {"name": "r"}, "alerts": [alert("a")]},
            {"labels": {"alertname": "B"}, "receiver": {"name": "r"}, "alerts": [alert("b", state="suppressed")]}]
    out = alerts.list_groups(Ctx([(200, body)]), "", "", True, True, True, 10, 0)
    assert out["groups"][0]["labels"] == {"alertname": "A"} and out["groups"][0]["items"] == []


def test_silences():
    body = [{"id": "11111111-2222-3333-4444-555555555555", "status": {"state": "expired"}, "matchers": [], "createdBy": "x",
             "comment": "", "startsAt": "2026-12-13T00:00:00Z", "endsAt": "2026-12-13T01:00:00Z"},
            {"id": "21111111-2222-3333-4444-555555555555", "status": {"state": "active"},
             "matchers": [{"name": "node", "value": "gpu0[34]", "isRegex": True, "isEqual": True}],
             "createdBy": "ops", "comment": "CHG1", "startsAt": "2026-12-14T22:00:00Z", "endsAt": "2026-12-15T02:00:00Z"}]
    out = silences.list_silences(Ctx([(200, body)]), "", "", 10)
    assert out["total"] == 1 and out["items"][0]["matchers"] == ['node=~"gpu0[34]"']
    assert out["byState"] == {"active": 1, "expired": 1}
    with pytest.raises(RwError):
        silences.get_silence(Ctx([]), "not-a-uuid")


def test_status_hash_and_receivers():
    ctx = Ctx([(200, {"cluster": {"name": "n", "status": "ready", "peers": [{"address": "1:9094"}]},
                      "config": {"original": "route: {}\n"}, "uptime": "2026-12-01T00:00:00Z",
                      "versionInfo": {"version": "0.28.1"}}), (200, [{"name": "null"}, {"name": "w"}])])
    out, config = status.get_status(ctx)
    assert out["receivers"] == ["null", "w"] and out["configBytes"] == 10 and config == "route: {}\n"


def test_poll_first_run_remembers_and_emits_nothing():
    evs, cur = events.poll(Ctx([(200, [alert("a"), alert("s", state="suppressed")])]), "", False)
    assert evs == [] and set(json.loads(cur)["open"]) == {"a"}


def test_poll_created_and_closed():
    first, cur = events.poll(Ctx([(200, [alert("a")])]), "", False)
    evs, cur2 = events.poll(Ctx([(200, [alert("b", starts="2026-12-14T23:10:00.000Z", node="n1")])]), cur, False)
    assert [(e["kind"], e["subject"]["key"]) for e in evs] == [("created", "b"), ("closed", "a")]
    created = evs[0]
    assert created["version"] == "2026-12-14T23:10:00.000Z" and created["self"] is False
    assert "node=n1" in created["match"]["label"] and created["match"]["receiver"] == ["servicenow-webhook"]
    assert evs[1]["payload"]["status"] == "resolved" and evs[1]["version"] == "2026-12-14T23:30:00.000Z"
    assert set(json.loads(cur2)["open"]) == {"b"}


def test_poll_suppressed_after_firing_stays_open():
    _, cur = events.poll(Ctx([(200, [alert("a")])]), "", False)
    evs, cur2 = events.poll(Ctx([(200, [alert("a", state="suppressed")])]), cur, False)
    assert evs == [] and set(json.loads(cur2)["open"]) == {"a"}


def test_poll_rejects_foreign_cursor():
    with pytest.raises(RwError) as exc:
        events.poll(Ctx([(200, [])]), '{"v":1,"at":1}', False)
    assert exc.value.code == "invalid_input"


def test_webhook():
    body = {"version": "4", "receiver": "runwhen", "status": "firing", "alerts": [
        {**alert("a"), "status": "firing", "endsAt": "0001-01-01T00:00:00Z"},
        {**alert("b"), "status": "resolved", "endsAt": "2026-12-14T23:20:00Z"}]}
    evs = events.from_webhook(body)
    assert [(e["kind"], e["version"]) for e in evs] == [("created", "2026-12-14T23:00:00.000Z"),
                                                         ("closed", "2026-12-14T23:20:00.000Z")]
    assert evs[0]["payload"]["receivers"] == ["runwhen"] and evs[0]["payload"]["endsAt"] is None
    with pytest.raises(RwError):
        events.from_webhook({"version": "3", "alerts": []})


@pytest.mark.parametrize("path", ["alerts", "/api/v2/alerts/groups", "silence/11111111-2222-3333-4444-555555555555"])
def test_explore_allows(path):
    assert explore.normalize(path)


@pytest.mark.parametrize("path", ["silence/x", "alerts?x=1", "../status", "silences/expire", "v1/alerts"])
def test_explore_denies(path):
    with pytest.raises(RwError):
        explore.normalize(path)


def _env(tmp_path, keys=None, url="https://am.example.com", context=""):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in (keys or {}).items():
        (ref / key).write_text(value + "\n")
    return {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_INPUT_SERVER_URL": url, "RW_AUTH_INPUT_CONTEXT_PATH": context,
            "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(tmp_path / "err")}


def test_auth_scripts(tmp_path):
    for name, module, keys, header in (
        ("b", basic, {"username": "u", "password": "p"}, "Authorization: Basic dTpw"),
        ("t", bearer, {"bearerToken": "tok"}, "Authorization: Bearer tok"),
        ("n", none, None, "Authorization:"),
    ):
        d = tmp_path / name
        d.mkdir()
        assert module.main(_env(d, keys, context="/alertmanager")) == 0
        lines = (d / "env").read_text().splitlines()
        assert lines == ["ALERTMANAGER_URL=https://am.example.com/alertmanager", f"ALERTMANAGER_AUTH_HEADER={header}"]


def test_basic_reads_username_and_password_keys(tmp_path):
    # The password may hold ':' (Basic splits on the first one); the username may not.
    ok = tmp_path / "ok"
    ok.mkdir()
    assert basic.main(_env(ok, {"username": "runwhen", "password": "pa:ss"})) == 0
    assert "ALERTMANAGER_AUTH_HEADER=Authorization: Basic cnVud2hlbjpwYTpzcw==" in (ok / "env").read_text()
    for name, keys, named in (
        ("colon", {"username": "run:when", "password": "s3cret"}, "username"),
        ("nopass", {"username": "runwhen"}, "password"),
        ("joined", {"credentials": "runwhen:s3cret"}, "username"),
    ):
        d = tmp_path / name
        d.mkdir()
        assert basic.main(_env(d, keys)) == 1
        err = json.loads((d / "err").read_text())
        assert err["code"] == "invalid_input" and named in err["message"] and "s3cret" not in err["message"]
