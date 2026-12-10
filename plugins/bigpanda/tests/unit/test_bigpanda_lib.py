"""Pure parts of bigpanda_base and the auth script, with the real SDK's RwError."""

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from runwhen_capability import RwError

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "connectors/bigpanda/lib/bigpanda_base"
SPEC = importlib.util.spec_from_file_location(
    "bigpanda_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("bigpanda_unit.util")
client = importlib.import_module("bigpanda_unit.client")
explore = importlib.import_module("bigpanda_unit.explore")
incidents = importlib.import_module("bigpanda_unit.incidents")
events = importlib.import_module("bigpanda_unit.events")
check = importlib.import_module("bigpanda_unit.check")
environments = importlib.import_module("bigpanda_unit.environments")

AUTH_SPEC = importlib.util.spec_from_file_location("bigpanda_auth", ROOT / "connectors/bigpanda/auth/api_key.py")
auth = importlib.util.module_from_spec(AUTH_SPEC)
AUTH_SPEC.loader.exec_module(auth)

NOW = datetime(2026, 12, 10, 5, 45, 0, tzinfo=timezone.utc)


class Ctx:
    """Answers each curl call with the next (status, body) and records the URL templates."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.urls = []
        self.argvs = []

    def now(self):
        return NOW

    def run(self, argv, timeout=None, check=None):
        self.argvs.append(argv)
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        return subprocess.CompletedProcess(argv, 0, json.dumps(body) + f"\n{status}\n", "")


def incident(iid, lc, active=True, host="ukapp01", check_="CPU high", start=None, status=None):
    return {
        "id": iid, "status": status or ("Critical" if active else "Ok"), "severity": "Critical", "active": active,
        "flapping": False, "start": start or lc - 60, "last_change": lc, "environments": ["env-1"],
        "alerts": [{"id": f"a-{iid}", "status": "Critical", "start": lc - 60, "last_change": lc,
                    "source_system": "oim.netcool", "primary_property": "host", "secondary_property": "check",
                    "host": host, "check": check_, "cmdb_ci": host}],
        "incident_tags": [{"tag_id": "business_app", "tag_value": "Treasury UK"}],
    }


# --- util ---------------------------------------------------------------------------------


def test_when_forms():
    assert util.when("", "since", NOW) is None
    assert util.when("1h", "since", NOW) == util.epoch(NOW) - 3600
    assert util.when("now-2d", "since", NOW) == util.epoch(NOW) - 2 * 86400
    assert util.when("1796880248", "since", NOW) == 1796880248
    assert util.when("2026-12-10T05:00:00Z", "since", NOW) == 1796878800
    with pytest.raises(RwError) as exc:
        util.when("yesterday", "since", NOW)
    assert exc.value.code == "invalid_input"


def test_bpql_quoting():
    assert util.bpql_value('a"b\\c') == '"a\\"b\\\\c"'
    assert util.bpql_in("host", ["a", ""]) == 'host IN ["a"]'
    assert util.bpql_in("host", []) == ""
    assert util.bpql_and("x = 1", "", "y = 2") == "(x = 1) AND (y = 2)"
    assert util.bpql_and("x = 1") == "x = 1"


def test_iso_of_epoch_seconds():
    assert util.iso(1796880248) == "2026-12-10T05:24:08Z"
    assert util.iso(None) is None and util.iso(0) is None and util.iso(True) is None


# --- client -------------------------------------------------------------------------------


def test_connection_environment_is_a_template_and_literals_are_encoded():
    argv = client.argv_for(f"environments/{client.environment_segment('')}/incidents", {"expand": "alerts"})
    assert "%BIGPANDA_ENVIRONMENT_ID" in argv
    assert argv[argv.index("--expand-url") + 1] == (
        "{{BIGPANDA_API_URL:trim}}/resources/v2.0/environments/{{BIGPANDA_ENVIRONMENT_ID:trim:url}}/incidents?expand=alerts"
    )
    assert "%BIGPANDA_ENVIRONMENT_ID" not in client.argv_for(f"environments/{client.environment_segment('env:1')}")
    assert client.environment_segment("env:1") == "env%3A1"
    for bad in ("a/b", "{{X}}", "a b"):
        with pytest.raises(RwError):
            client.environment_segment(bad)


def test_client_reads_both_error_shapes():
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(404, {"status": 404, "errors": ["Record Not Found"]})]), "environments/x")
    assert exc.value.code == "not_found" and "Record Not Found" in str(exc.value)
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(401, {"status": 401, "message": "Unauthorized"})]), "environments")
    assert exc.value.code == "permission_denied" and exc.value.details["status"] == 401


# --- explore ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [
    "environments", "/resources/v2.0/environments/env-1", "environments/{environmentId}/incidents",
    "environments/5f00/incidents/5f0000000000000000000a01", "incidents/5f00/activities", "incidents/tags/definitions",
])
def test_explore_allows_reads(path):
    assert explore.normalize(path)


@pytest.mark.parametrize("path", [
    "api-keys", "users", "roles", "integrations", "environments/../users", "environments?x=1",
    "environments/a/incidents/b/merge", "/resources/v2.1/roles",
])
def test_explore_denies_everything_else(path):
    with pytest.raises(RwError) as exc:
        explore.normalize(path)
    assert exc.value.code == "invalid_input"


def test_explore_placeholder_becomes_the_connection_environment():
    ctx = Ctx([(200, {"total": 0, "items": []})])
    out = explore.api_get(ctx, "environments/{environmentId}/incidents", {"query": "host = a"}, 10000)
    assert "{{BIGPANDA_ENVIRONMENT_ID:trim:url}}" in ctx.urls[0]
    assert out["path"] == "/resources/v2.0/environments/{environmentId}/incidents"


def test_explore_bound_cuts_a_list_answer():
    doc, omitted = explore.bound([{"id": str(i), "pad": "x" * 100} for i in range(100)], 2000)
    assert len(json.dumps(doc)) <= 2000 and omitted["$"] > 0


# --- incidents ----------------------------------------------------------------------------


def test_compact_incident_collects_hosts_checks_sources_and_tags():
    out = incidents.compact(incident("i1", 1796880248))
    assert out["title"] == "ukapp01 - CPU high"
    assert out["hosts"] == ["ukapp01"] and out["checks"] == ["CPU high"] and out["sourceSystems"] == ["oim.netcool"]
    assert out["incidentTags"] == {"business_app": "Treasury UK"}
    assert out["alerts"][0]["tags"]["cmdb_ci"] == "ukapp01"
    assert out["lastChange"] == "2026-12-10T05:24:08Z" and out["active"] is True


def test_list_pages_with_page_only_and_stops_on_a_short_page():
    page1 = {"total": 13, "items": [incident(f"i{n}", 1796880000 - n) for n in range(10)]}
    page2 = {"total": 13, "items": [incident(f"j{n}", 1796870000 - n) for n in range(3)]}
    ctx = Ctx([(200, page1), (200, page2)])
    out = incidents.list_incidents(ctx, "", "host = ukapp01", "active", "", "", "last_change", 50)
    assert out["total"] == 13 and out["omitted"] == 0 and len(out["items"]) == 13
    assert "page_size" not in ctx.urls[0] and "page=" not in ctx.urls[0] and "&page=2" in ctx.urls[1]
    assert "folder=active" in ctx.urls[0] and "query=host%20%3D%20ukapp01" in ctx.urls[0]


def test_list_refuses_unknown_folder_and_sort():
    with pytest.raises(RwError):
        incidents.list_incidents(Ctx([]), "", "", "open", "", "", "last_change", 10)
    with pytest.raises(RwError):
        incidents.list_incidents(Ctx([]), "", "", "", "", "", "severity", 10)


# --- events -------------------------------------------------------------------------------


def test_poll_without_cursor_remembers_open_and_emits_nothing():
    ctx = Ctx([(200, {"total": 2, "items": [incident("open", 1796880248), incident("done", 1796880000, active=False)]})])
    evs, cursor = events.poll(ctx, "", {}, 120, 10)
    state = json.loads(cursor)
    assert evs == [] and state["open"] == ["open"] and state["lc"] == 1796880248
    assert "expand=alerts" in ctx.urls[0] and "sort_by" not in ctx.urls[0]


def test_poll_emits_created_updated_closed_oldest_first():
    lc = 1796880000
    cursor = events.make_cursor(lc, ["known-open", "known-closing"], {"known-open": lc - 300}, 120)
    body = {"total": 5, "items": [
        incident("known-closing", lc + 90, active=False),
        incident("new", lc + 60),
        incident("known-open", lc + 30),
        incident("never-seen-resolved", lc + 20, active=False),
        incident("stale", lc - 500),
    ]}
    evs, nxt = events.poll(Ctx([(200, body)]), cursor, {}, 120, 10)
    assert [(e["kind"], e["subject"]["key"]) for e in evs] == [
        ("updated", "known-open"), ("created", "new"), ("closed", "known-closing")]
    assert all(e["self"] is False and e["subject"]["type"] == "incident" for e in evs)
    assert evs[1]["match"]["host"] == ["ukapp01"] and evs[1]["match"]["incidentTag"] == ["business_app:Treasury UK"]
    state = json.loads(nxt)
    assert state["lc"] == lc + 90 and sorted(state["open"]) == ["known-open", "new"]


def test_poll_does_not_repeat_a_change_in_the_overlap():
    lc = 1796880000
    first = incident("i1", lc)
    cursor = events.make_cursor(lc, ["i1"], {"i1": lc}, 120)
    evs, _ = events.poll(Ctx([(200, {"total": 1, "items": [first]})]), cursor, {}, 120, 10)
    assert evs == []


def test_poll_pushdown_is_bpql():
    query = events.pushdown({"severity": ["Critical", "bogus"], "host": ["ukapp01"], "sourceSystem": ["oim.netcool"]})
    assert query == '(severity IN ["Critical"]) AND (host IN ["ukapp01"]) AND (source_system IN ["oim.netcool"])'
    assert events.pushdown({}) == ""


def test_poll_stops_paging_below_the_floor():
    lc = 1796880000
    page1 = {"items": [incident(f"i{n}", lc + 100 - n * 50) for n in range(10)]}
    ctx = Ctx([(200, page1)])
    events.poll(ctx, events.make_cursor(lc, [], {}, 120), {}, 120, 10)
    assert len(ctx.urls) == 1


def test_poll_rejects_foreign_cursor():
    with pytest.raises(RwError) as exc:
        events.poll(Ctx([]), '{"v":1,"at":5,"open":[]}', {}, 120, 10)
    assert exc.value.code == "invalid_input"


def test_cursor_is_capped():
    cursor = events.make_cursor(10_000, [f"i{n}" for n in range(900)], {f"r{n}": 10_000 for n in range(900)}, 60)
    state = json.loads(cursor)
    assert len(state["open"]) == events.MAX_OPEN_IDS and len(state["recent"]) == events.MAX_RECENT


# --- check --------------------------------------------------------------------------------


def test_check_probes_view_rules_and_leaves_full_unverified():
    ctx = Ctx([(200, [{"id": "env-1", "name": "Env 1"}]), (200, {"total": 1, "items": []})])
    rules = [{"resource": "environments", "access": "view"}, {"resource": "incidents", "access": "view"},
             {"resource": "incidents", "access": "full"}, {"scope": "problems.read"}]
    out = check.check(ctx, rules)
    assert [r["verdict"] for r in out["access"]["rules"]] == ["granted", "granted", "unverified", "unverified"]
    assert out["key"]["environments"] == ["env-1"]


def test_check_denies_on_403_and_404():
    ctx = Ctx([(403, {"status": 403, "errors": ["Forbidden"]}), (404, {"status": 404, "errors": ["Record Not Found"]})])
    rules = [{"resource": "incidents", "access": "view"}, {"resource": "incidents", "access": "view", "environment": "other"}]
    out = check.check(ctx, rules)
    assert [r["verdict"] for r in out["access"]["rules"]] == ["denied", "denied"]
    assert "probed" in out["key"] and out["key"]["environments"] is None


def test_check_bad_key_fails():
    with pytest.raises(RwError) as exc:
        check.check(Ctx([(401, {"status": 401, "message": "Unauthorized"})]), [{"resource": "environments", "access": "view"}])
    assert exc.value.code == "permission_denied"


# --- environments and auth ----------------------------------------------------------------


def test_environment_compact_reads_filter_or_condition():
    assert environments.compact({"id": "e", "condition": "host = a"})["filter"] == "host = a"
    assert environments.compact({"id": "e", "filter": "host = b", "created_on": 1775001600})["createdOn"] == "2026-04-01T00:00:00Z"


def test_auth_script_builds_env(tmp_path):
    (tmp_path / "apiKey").write_text("0123456789abcdef0123456789abcdef\n")
    env = {"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_API_URL": "https://api.bigpanda.io/",
           "RW_AUTH_INPUT_ENVIRONMENT_ID": "63bd568809cb331300ffa555"}
    assert auth.build(env) == [
        ("BIGPANDA_API_URL", "https://api.bigpanda.io"),
        ("BIGPANDA_ENVIRONMENT_ID", "63bd568809cb331300ffa555"),
        ("BIGPANDA_API_KEY", "0123456789abcdef0123456789abcdef"),
    ]


@pytest.mark.parametrize("url", ["https://api.bigpanda.io/resources/v2.0", "api.bigpanda.io", ""])
def test_auth_script_refuses_bad_url(tmp_path, url):
    (tmp_path / "apiKey").write_text("0123456789abcdef0123456789abcdef")
    with pytest.raises(auth.AuthError) as exc:
        auth.build({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_API_URL": url, "RW_AUTH_INPUT_ENVIRONMENT_ID": "e"})
    assert "0123456789abcdef" not in exc.value.message


def test_auth_script_refuses_bearer_prefix(tmp_path):
    (tmp_path / "apiKey").write_text("Bearer0123")
    with pytest.raises(auth.AuthError):
        auth.build({"RW_AUTH_REF_DIR": str(tmp_path), "RW_AUTH_INPUT_API_URL": "https://api.bigpanda.io", "RW_AUTH_INPUT_ENVIRONMENT_ID": "e"})
