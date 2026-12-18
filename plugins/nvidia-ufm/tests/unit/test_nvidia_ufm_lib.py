"""Pure parts of nvidia_ufm_base and the auth scripts, with the real SDK's RwError; the lib copies and
the declared permissions agree with the connector."""

import base64
import importlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest
import yaml
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
CONNECTOR = ROOT / "connectors/nvidia-ufm"
PACKAGE = CONNECTOR / "lib/nvidia_ufm_base"
SPEC = importlib.util.spec_from_file_location("ufm_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)])
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
alarms = importlib.import_module("ufm_unit.alarms")
check = importlib.import_module("ufm_unit.check")
client = importlib.import_module("ufm_unit.client")
discovery = importlib.import_module("ufm_unit.discovery")
events = importlib.import_module("ufm_unit.events")
explore = importlib.import_module("ufm_unit.explore")
links = importlib.import_module("ufm_unit.links")
ports = importlib.import_module("ufm_unit.ports")
systems = importlib.import_module("ufm_unit.systems")
telemetry = importlib.import_module("ufm_unit.telemetry")
util = importlib.import_module("ufm_unit.util")


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"ufm_auth_{name}", CONNECTOR / f"auth/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


token_auth = load_script("access_token")
basic_auth = load_script("basic")
NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
KINDS = ("connectors", "discovery", "events", "skills")


class Ctx:
    """Answers each curl call with the next (status, body) and records the URLs and errors."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []
        self.errors = []

    def now(self):
        return NOW

    def run(self, argv, timeout=None, check=None):
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, text + f"\n{status}", "")

    def error(self, code, message, scope=None, **_):
        self.errors.append((code, message, scope))


# --- the folders' copies, permissions and tasks ------------------------------------------------


def lib_copies():
    return sorted(p for kind in KINDS for p in ROOT.glob(f"{kind}/*/lib/nvidia_ufm_base"))


def test_every_folder_with_scripts_carries_an_identical_copy_of_the_lib():
    reference = {p.name: p.read_bytes() for p in PACKAGE.glob("*.py")}
    folders = {p.parent.parent for p in ROOT.glob("*/*/scripts/*.py")}
    assert folders == {p.parent.parent for p in lib_copies()}
    for copy in lib_copies():
        assert {p.name: p.read_bytes() for p in copy.glob("*.py")} == reference, f"{copy} differs from the connector's"


def test_every_script_starts_with_the_rw_compat_block():
    for script in ROOT.glob("*/*/scripts/*.py"):
        assert script.read_text().startswith("# rw-compat:"), script


def all_tasks():
    for tasks in ROOT.glob("*/*/tasks.yaml"):
        for task in yaml.safe_load(tasks.read_text())["tasks"]:
            yield tasks.parent, task


def test_every_declared_permission_is_a_ufm_rule_the_check_can_probe():
    schema = json.loads((CONNECTOR / "schemas/ufm-permission.json").read_text())
    seen = 0
    for _, task in all_tasks():
        for rule in task.get("permissions") or []:
            jsonschema.validate(rule, schema)
            route, method = check.parse_rule(rule)
            assert method == "GET" and route in check.PROBES, (task["name"], rule)
            seen += 1
    assert seen


def test_every_task_is_read_only():
    for folder, task in all_tasks():
        assert task["readOnly"] is True, (folder.name, task["name"])


def test_the_connector_and_discovery_name_tasks_that_exist():
    connector = yaml.safe_load((CONNECTOR / "connector.yaml").read_text())
    assert connector["check"] in {t["name"] for t in yaml.safe_load((CONNECTOR / "tasks.yaml").read_text())["tasks"]}
    disc = yaml.safe_load((ROOT / "discovery/nvidia-ufm/discovery.yaml").read_text())
    assert disc["task"] in {t["name"] for t in yaml.safe_load((ROOT / "discovery/nvidia-ufm/tasks.yaml").read_text())["tasks"]}


def test_every_auth_method_lists_the_secret_keys_its_script_reads():
    connector = yaml.safe_load((CONNECTOR / "connector.yaml").read_text())
    for name, method in connector["authMethods"].items():
        keys = [k["name"] for s in method["setup"]["steps"] if s["type"] == "secret" for k in s["keys"]]
        script = load_script(Path(method["script"]).stem)
        assert keys == list(script.KEYS), name
        assert "k8s-secret" in method["accepts"] and "ufmUrl" in method["inputs"]
    assert list(connector["authMethods"]) == ["access-token", "basic"]


def test_match_fields_exist_in_the_payload_schema():
    event = yaml.safe_load((ROOT / "events/nvidia-ufm-alarm/event.yaml").read_text())
    schema = json.loads((ROOT / "events/nvidia-ufm-alarm/schemas/alarm-event.v1.json").read_text())
    for field in event["matchFields"].values():
        assert field["path"] in schema["properties"]
    assert {name for name, _ in alarms.MATCH} == set(event["matchFields"])


# --- client ------------------------------------------------------------------------------------


def test_argv_holds_templates_only_and_encodes_lists(monkeypatch):
    monkeypatch.delenv("UFM_VERIFY_TLS", raising=False)
    argv = client.argv_for("telemetry", {"members": client.list_param(["a_1", "b_2"]), "empty": ""})
    assert "--insecure" not in argv
    assert "{{UFM_API_URL:trim}}/telemetry?members=%5Ba_1%2Cb_2%5D" in argv
    assert "Authorization: {{UFM_AUTH:trim}}" in argv
    monkeypatch.setenv("UFM_VERIFY_TLS", "false")
    assert "--insecure" in client.argv_for("app/alarms")


def test_client_maps_statuses_and_reads_apache_pages():
    page = "<html><head>\n<title>401 Unauthorized</title>\n</head><body>no</body></html>"
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(401, page)]), "app/alarms")
    assert exc.value.code == "permission_denied" and "401 Unauthorized" in exc.value.message
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(404, {"error": "Alarm 9 not found"})]), "app/alarms/9")
    assert exc.value.code == "not_found" and exc.value.message == "Alarm 9 not found"
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(503, "busy")]), "app/alarms")
    assert exc.value.code == "unreachable"


def test_items_and_one_accept_both_answer_shapes():
    assert client.items({"total_resources": 1, "data": [{"a": 1}]}) == [{"a": 1}]
    assert client.one([{"a": 1}]) == {"a": 1} and client.one({"a": 1}) == {"a": 1} and client.one([]) is None


# --- util --------------------------------------------------------------------------------------


def test_times():
    assert util.ufm_time("2026-12-14 03:00:14") == "2026-12-14T03:00:14Z"
    assert util.ufm_time(1797291240) == "2026-12-14T23:34:00Z"
    assert util.ufm_time("N/A") is None and util.ufm_time("Wed Apr 29 00:05:32 2026") is None
    assert util.since_cutoff("2h", NOW) == "2026-12-14T10:00:00Z"
    assert util.since_cutoff("-30min", NOW) == "2026-12-14T11:30:00Z"
    assert util.since_cutoff("", NOW) is None
    assert util.relative_time("6h", "start", "-1h") == "-6h"
    assert util.relative_time("", "start", "-1h") == "-1h"
    assert util.relative_time("30m", "start", "-1h") == "-30min"
    for bad in ("yesterday", "1y"):
        with pytest.raises(RwError):
            util.since_cutoff(bad, NOW)


@pytest.mark.parametrize("path, system", [
    ("Switch: sw-ufm-qm01 / 33", "sw-ufm-qm01"),
    ("Computer: r-ufm77 / mlx5_0", "r-ufm77"),
    ("default(5) / Switch: sw-ufm-ndr03 / 1/26/2", "sw-ufm-ndr03"),
    ("osl1-r07-ibl01 / 8", "osl1-r07-ibl01"),
    ("Grid", None),
    ("default(2)", None),
    (None, None),
])
def test_system_of_path(path, system):
    assert util.system_of_path(path) == system


def test_severity_order():
    assert util.at_least("Critical", "Major") and not util.at_least("Warning", "Major") and util.at_least("Info", "")
    with pytest.raises(RwError):
        util.severity("bad")


# --- check -------------------------------------------------------------------------------------


def test_check_probes_get_routes_and_never_writes():
    ctx = Ctx([(200, {"ufm_release_version": "6.26.1-3", "plugins": {}}), (200, []), (403, "<title>403 Forbidden</title>")])
    rules = [{"route": "/resources/systems", "method": "GET"}, {"route": "/ufmRestV3/app/alarms", "method": "GET"},
             {"route": "/app/alarms", "method": "DELETE"}, {"route": "/monitoring/inventory", "method": "GET"}, {"scope": "x"}]
    out = check.check(ctx, rules)
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "denied", "unverified", "unverified", "unverified"]
    assert out["server"]["ufmReleaseVersion"] == "6.26.1-3"
    assert len(ctx.urls) == 3


def test_check_fails_on_a_refused_credential():
    with pytest.raises(RwError) as exc:
        check.check(Ctx([(401, "<title>401 Unauthorized</title>")]), [{"route": "/resources/systems", "method": "GET"}])
    assert exc.value.code == "permission_denied"


def test_check_a_404_on_a_named_route_is_reachable():
    ctx = Ctx([(200, {}), (404, {"error": "System 0000000000000000 not found"})])
    out = check.check(ctx, [{"route": "/resources/systems/<system_name>", "method": "GET"}])
    assert out["access"]["rules"][0]["verdict"] == "granted"


@pytest.mark.parametrize("rule", [{"route": "resources/ports", "method": "get"}, {"route": "/ufmRest/resources/ports/", "method": "GET"}])
def test_parse_rule_normalizes(rule):
    assert check.parse_rule(rule)[0] == "/resources/ports"


# --- explore -----------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["resources/systems", "/ufmRest/resources/ports/72b68d41e11c7048_8", "ufmRestV3/app/alarms/12",
                                  "/ufmRestV2/periodic_health/last_report", "monitoring/inventory", "telemetry"])
def test_explore_allows_reads(path):
    assert explore.normalize(path)


@pytest.mark.parametrize("path", ["app/tokens", "app/users", "app/roles_access_control/roles", "app/client_authentication/settings",
                                  "app/smtp", "resources/ports?active=true", "resources/systems/../../app/tokens", "backup", ""])
def test_explore_denies_everything_else(path):
    with pytest.raises(RwError) as exc:
        explore.normalize(path)
    assert exc.value.code == "invalid_input"


def test_explore_bounds_a_top_level_list():
    doc = [{"name": f"{i:016x}_1", "pad": "x" * 50} for i in range(200)]
    cut, omitted = explore.bound(doc, 2000)
    assert omitted["$"] > 0 and len(json.dumps(cut, separators=(",", ":"))) <= 2000
    assert explore.clean_params({"attributes": ["A", "B"], "active": True}) == {"attributes": "[A,B]", "active": "true"}


# --- systems, ports, links, telemetry ----------------------------------------------------------


def test_system_compact_and_port_cable_keys():
    row = systems.compact({"name": "0x72B68D41E11C7048", "system_name": "leaf", "type": "Switch", "ports": ["x_2", "x_10", "x_1"], "ip": "N/A"})
    assert row["name"] == "72b68d41e11c7048" and row["type"] == "switch" and row["ip"] is None and row["ports"] == ["x_1", "x_2", "x_10"]
    assert ports.cable({"pn": "A", "sn": "B", "rev": "C"}) == ports.cable({"part_number": "A", "serial_number": "B", "revision": "C"})


def test_port_problems():
    healthy = ports.compact({"name": "a_1", "logical_state": "Active", "high_ber_severity": "N/A", "severity": "Info"})
    ber = ports.compact({"name": "a_2", "logical_state": "Active", "high_ber_severity": "Warning", "severity": "Warning"})
    down = ports.compact({"name": "a_3", "logical_state": "Down", "high_ber_severity": "N/A", "severity": "Info"})
    assert [ports.is_unhealthy(p) for p in (healthy, ber, down)] == [False, True, True]
    with pytest.raises(RwError):
        ports.port_name("osl1-r07-ibl01/8")


def test_link_port_names_fall_back_to_guid_and_number():
    row = links.compact({"name": "x", "source_guid": "AA" * 8, "source_port": "1", "destination_port_name": "bb" * 8 + "_8", "width": "", "severity": "Info"})
    assert row["sourcePort"] == "aa" * 8 + "_1" and row["destinationPort"] == "bb" * 8 + "_8" and links.is_degraded(row)


def test_telemetry_parses_both_shapes():
    per_member = {"p_1": {"SymbolErrorCounter": [[1797291240, 0], [1797291300, 5]]}}
    documented = {"data": {"2026-12-14 23:34:00": {"Port": {"p_1": {"statistics": {"SymbolErrorCounter": 0}}}},
                           "2026-12-14 23:35:00": {"Port": {"p_1": {"statistics": {"SymbolErrorCounter": 5}}}}}}
    assert telemetry.parse(per_member) == telemetry.parse(documented)
    summary = telemetry.summarize(telemetry.parse(per_member), max_points=1)["p_1"]["SymbolErrorCounter"]
    assert (summary["delta"], summary["samples"], len(summary["points"])) == (5, 2, 1)


def test_telemetry_inputs():
    assert telemetry.members_of(["0x72B68D41E11C7048_8", "72b68d41e11c7048_8"]) == ["72b68d41e11c7048_8"]
    with pytest.raises(RwError):
        telemetry.members_of([])
    with pytest.raises(RwError):
        telemetry.attributes_of(["bad name"])


def test_discovery_links_hosts_to_switches_through_the_systems_port_lists():
    rows = [systems.compact({"name": "s1", "type": "switch", "ports": ["s1_1", "s1_2"]}),
            systems.compact({"name": "s2", "type": "switch", "ports": ["s2_1"]}),
            systems.compact({"name": "h1", "type": "host", "ports": ["hca1_1", "hca2_1"]})]
    link_rows = [links.compact({"source_guid": "hca1", "source_port": "1", "destination_guid": "s1", "destination_port": "1"}),
                 links.compact({"source_guid": "hca2", "source_port": "1", "destination_guid": "s2", "destination_port": "1"}),
                 links.compact({"source_guid": "s1", "source_port": "2", "destination_guid": "s2", "destination_port": "9"})]
    assert discovery.linked_switches(rows, link_rows) == {"s1": ["s2"], "s2": ["s1"], "h1": ["s1", "s2"]}


# --- alarms and the alarm.changed poll ---------------------------------------------------------


def doc_alarm(alarm_id, count, name="Link HW Error", severity="Warning"):
    return {"id": alarm_id, "type": "IBPort", "name": name, "event_type": 112, "severity": severity, "timestamp": "2026-12-14 11:00:00",
            "counter": "Infiniband_LinkDowned", "event_count": count, "object_name": "aa_1", "object_path": "Switch: sw1 / 1"}


def sut_alarm(alarm_id, count):
    return {"id": alarm_id, "name": "Link went down", "event_type_id": 913, "severity": "Critical", "type": "Port", "object_name": "aa_8",
            "object_path": "leaf / 8", "timestamp": "2026-12-14 11:00:00", "counter": count, "last_timestamp": "2026-12-14 11:50:00"}


def test_alarm_compact_reads_both_shapes():
    doc, sut = alarms.compact(doc_alarm(3, 2)), alarms.compact(sut_alarm(4, 3))
    assert (doc["eventType"], doc["eventCount"], doc["counterName"], doc["systemName"]) == ("112", 2, "Infiniband_LinkDowned", "sw1")
    assert (sut["eventType"], sut["eventCount"], sut["counterName"], sut["systemName"]) == ("913", 3, None, "leaf")


def test_poll_without_cursor_remembers_open_alarms_and_emits_nothing():
    events_, cursor = alarms.poll(Ctx([(200, [sut_alarm(4, 3)])]), "")
    assert events_ == [] and json.loads(cursor)["open"] == {"4": 3}


def test_poll_emits_created_updated_closed_oldest_first():
    cursor = json.dumps({"v": 1, "at": 1, "open": {"3": 1, "9": 1, "4": 3}})
    out, nxt = alarms.poll(Ctx([(200, [doc_alarm(3, 2), sut_alarm(4, 3), doc_alarm(5, 1, "BER", "Critical")])]), cursor)
    assert [(e["kind"], e["subject"]["key"]) for e in out] == [("created", "5"), ("updated", "3"), ("closed", "9")]
    assert all(e["self"] is False and e["subject"]["type"] == "alarm" for e in out)
    assert json.loads(nxt)["open"] == {"3": 2, "4": 3, "5": 1}


def test_poll_caps_events_and_keeps_the_rest_for_the_next_run():
    many = [sut_alarm(i, 1) for i in range(alarms.MAX_EVENTS + 5)]
    out, nxt = alarms.poll(Ctx([(200, many)]), json.dumps({"v": 1, "at": 1, "open": {}}))
    assert len(out) == alarms.MAX_EVENTS and len(json.loads(nxt)["open"]) == alarms.MAX_EVENTS


def test_poll_rejects_a_foreign_cursor_before_any_call():
    ctx = Ctx([])
    with pytest.raises(RwError) as exc:
        alarms.poll(ctx, "2026-12-14T11:00:00Z")
    assert exc.value.code == "invalid_input" and ctx.urls == []


def test_list_events_window_and_order():
    rows = [{"id": 1, "name": "A", "severity": "Info", "timestamp": "2026-12-14 08:00:00"},
            {"id": 2, "name": "B", "severity": "Critical", "timestamp": "2026-12-14 11:30:00"},
            {"id": 3, "name": "C", "severity": "Warning", "timestamp": "2026-12-14 11:45:00"}]
    out = events.list_events(Ctx([(200, rows)]), "", "Warning", "", "", "", "2h", 10)
    assert [r["id"] for r in out["items"]] == ["3", "2"] and out["since"] == "2026-12-14T10:00:00Z"


# --- auth scripts ------------------------------------------------------------------------------


def test_token_auth_builds_env(tmp_path):
    (tmp_path / "accessToken").write_text("czQYeCfKIeXqlwSqtorunOPysaSp2r\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_UFM_URL": "https://ufm.example.com/", "RW_AUTH_INPUT_VERIFY_TLS": "false"}
    assert token_auth.build(env) == [("UFM_URL", "https://ufm.example.com"), ("UFM_API_URL", "https://ufm.example.com/ufmRestV3"),
                                     ("UFM_AUTH", "Basic czQYeCfKIeXqlwSqtorunOPysaSp2r"), ("UFM_VERIFY_TLS", "false")]


def test_basic_auth_builds_env_from_username_and_password(tmp_path):
    (tmp_path / "username").write_text("runwhen-ro\n")
    (tmp_path / "password").write_text("pa:ss\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_UFM_URL": "http://ufm-215.localhost:8219"}
    built = dict(basic_auth.build(env))
    assert built["UFM_API_URL"] == "http://ufm-215.localhost:8219/ufmRest" and built["UFM_VERIFY_TLS"] == "true"
    assert base64.b64decode(built["UFM_AUTH"].split(" ", 1)[1]).decode() == "runwhen-ro:pa:ss"


@pytest.mark.parametrize("url", ["https://ufm.example.com/ufmRest", "ufm.example.com", ""])
def test_auth_refuses_a_bad_url_without_echoing_the_secret(tmp_path, url):
    (tmp_path / "accessToken").write_text("SECRET-TOKEN")
    with pytest.raises(token_auth.AuthError) as exc:
        token_auth.build({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_UFM_URL": url})
    assert "SECRET" not in exc.value.message


@pytest.mark.parametrize("keys, named", [
    ({"username": "us er", "password": "s3cret"}, "username"),
    ({"username": "us:er", "password": "s3cret"}, "username"),
    ({"username": "runwhen-ro"}, "password"),
    ({"username": "runwhen-ro", "password": ""}, "password"),
    ({"credentials": "runwhen-ro:s3cret"}, "username"),
])
def test_basic_auth_refuses_a_bad_or_missing_key_without_echoing_it(tmp_path, keys, named):
    for key, value in keys.items():
        (tmp_path / key).write_text(value)
    with pytest.raises(basic_auth.AuthError) as exc:
        basic_auth.build({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_UFM_URL": "https://ufm.example.com"})
    assert named in exc.value.message and "s3cret" not in exc.value.message


def test_auth_script_writes_the_error_file(tmp_path):
    out_err = tmp_path / "err"
    rc = token_auth.main({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_UFM_URL": "https://ufm.example.com",
                          "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(out_err)})
    assert rc == 1 and json.loads(out_err.read_text())["code"] == "invalid_input"
