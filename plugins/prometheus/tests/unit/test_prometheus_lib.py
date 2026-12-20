"""Pure parts of prometheus_base and the auth scripts, with the real SDK's RwError."""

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
PACKAGE = ROOT / "connectors/prometheus/lib/prometheus_base"
SPEC = importlib.util.spec_from_file_location(
    "prometheus_unit", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
util = importlib.import_module("prometheus_unit.util")
client = importlib.import_module("prometheus_unit.client")
check = importlib.import_module("prometheus_unit.check")
query = importlib.import_module("prometheus_unit.query")
rules = importlib.import_module("prometheus_unit.rules")
targets = importlib.import_module("prometheus_unit.targets")
explore = importlib.import_module("prometheus_unit.explore")
signals = importlib.import_module("prometheus_unit.signals")
discovery = importlib.import_module("prometheus_unit.discovery")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


basic = _load("prometheus_auth_basic", ROOT / "connectors/prometheus/auth/basic.py")
bearer = _load("prometheus_auth_bearer", ROOT / "connectors/prometheus/auth/bearer_token.py")
none = _load("prometheus_auth_none", ROOT / "connectors/prometheus/auth/none.py")

NOW = datetime(2026, 12, 14, 23, 30, 0, tzinfo=timezone.utc)
NOW_S = NOW.timestamp()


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
        self.urls.append(argv[argv.index("--expand-url") + 1])
        status, body = self.answers.pop(0)
        text = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(argv, 0, text + f"\n{status}", "")


def ok(data):
    return {"status": "success", "data": data}


# --- every folder carries the same lib ------------------------------------------------------


def test_every_folder_has_the_same_lib():
    copies = [p for p in ROOT.glob("*/*/lib/prometheus_base") if p != PACKAGE]
    assert len(copies) == 6
    for copy in copies:
        cmp = filecmp.dircmp(PACKAGE, copy, ignore=["__pycache__"])
        assert not cmp.left_only and not cmp.right_only and not cmp.diff_files, copy


def test_every_script_has_the_rw_compat_block():
    for script in ROOT.glob("*/*/scripts/*.py"):
        assert script.read_text().startswith("# rw-compat:"), script


# --- util -----------------------------------------------------------------------------------


def test_durations_and_moments():
    assert util.duration("90s", "x") == 90
    assert util.duration("1h30m", "x") == 5400
    assert util.duration("15", "x") == 15
    assert util.moment("", NOW_S, "t") == NOW_S
    assert util.moment("now-1h", NOW_S, "t") == NOW_S - 3600
    assert util.moment("2h", NOW_S, "t") == NOW_S - 7200
    assert util.moment("1797290000", NOW_S, "t") == 1797290000.0
    assert util.moment("2026-12-14T23:00:00Z", NOW_S, "t") == NOW_S - 1800
    with pytest.raises(RwError) as exc:
        util.moment("yesterday", NOW_S, "t")
    assert exc.value.code == "invalid_input"


def test_numbers_and_times():
    assert util.number("1.5") == 1.5
    assert util.number("NaN") is None and util.number("+Inf") is None
    assert util.sample("NaN") == {"value": None, "raw": "NaN"}
    assert util.iso_text("2026-12-14T23:31:05.123456789Z") == "2026-12-14T23:31:05.123Z"
    assert util.iso_text("0001-01-01T00:00:00Z") is None
    assert util.fmt_seconds(5400) == "1h30m"


# --- client ---------------------------------------------------------------------------------


def test_url_template_encodes_values_and_repeats_lists():
    url = client.url_for("series", {"match[]": ['up{job="a"}', "{{X}}"], "start": "1"})
    assert url.startswith("{{PROMETHEUS_URL:trim}}/api/v1/series?")
    assert "%7B%7BX%7D%7D" in url and url.count("match%5B%5D=") == 2


def test_argv_keeps_secrets_out():
    argv = client.argv_for("query", [("query", "up")])
    assert "{{PROMETHEUS_AUTH_HEADER:trim}}" in argv and "--max-filesize" in argv
    assert not any("Basic " in a or "Bearer " in a for a in argv)


@pytest.mark.parametrize("status,body,code", [
    (401, "Unauthorized\n", "permission_denied"),
    (404, "404 page not found", "not_found"),
    (400, {"status": "error", "errorType": "bad_data", "error": "parse error"}, "invalid_input"),
    (422, {"status": "error", "errorType": "execution", "error": "too many samples"}, "invalid_input"),
    (503, {"status": "error", "errorType": "timeout", "error": "query timed out"}, "timeout"),
    (502, "Bad Gateway", "unreachable"),
])
def test_client_error_codes(status, body, code):
    with pytest.raises(RwError) as exc:
        client.get(Ctx([(status, body)]), "query", [("query", "up")])
    assert exc.value.code == code


def test_client_missing_credential():
    class Missing(Ctx):
        def run(self, argv, timeout=None, check=None):
            return subprocess.CompletedProcess(argv, 2, "", "curl: option --variable: variable expansion failure")
    with pytest.raises(RwError) as exc:
        client.get(Missing([]), "query")
    assert exc.value.code == "permission_denied"


# --- check ----------------------------------------------------------------------------------


def test_check_grants_denies_and_marks_unknown_rules():
    ctx = Ctx([(200, ok({"version": "3.7.3"})), (200, ok({"resultType": "vector", "result": []})),
               (404, "404 page not found")])
    out = check.check(ctx, [{"api": "query"}, {"api": "targets"}, {"api": "status"}, {"table": "x"}])
    verdicts = [r["verdict"] for r in out["access"]["rules"]]
    assert verdicts == ["granted", "denied", "granted", "unverified"]
    assert out["server"]["version"] == "3.7.3"
    assert out["server"]["families"] == {"status": "ok", "query": "ok", "targets": "absent"}


def test_check_every_probe_refused_is_a_bad_credential():
    ctx = Ctx([(401, "Unauthorized\n"), (401, "Unauthorized\n")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [{"api": "query"}, {"api": "status"}])
    assert exc.value.code == "permission_denied"


def test_check_without_family_rules_probes_query():
    ctx = Ctx([(200, ok({"resultType": "vector", "result": []}))])
    out = check.check(ctx, [{"scope": "x"}])
    assert "/api/v1/query?" in ctx.urls[0]
    assert out["access"]["rules"][0]["verdict"] == "unverified"


def test_check_no_rules_good_credential_probes_query():
    ctx = Ctx([(200, ok({"resultType": "vector", "result": []}))])
    out = check.check(ctx, [])
    assert out["access"]["rules"] == []
    assert len(ctx.urls) == 1 and "/api/v1/query?" in ctx.urls[0]


def test_check_no_rules_bad_credential_is_denied():
    ctx = Ctx([(401, "Unauthorized\n")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "permission_denied"
    assert len(ctx.urls) == 1


def test_check_no_rules_default_probe_404_is_not_found():
    with pytest.raises(RwError) as exc:
        check.check(Ctx([(404, "404 page not found")]), [])
    assert exc.value.code == "not_found"


def test_check_no_rules_default_probe_405_is_not_found():
    ctx = Ctx([(405, "method not allowed")])
    with pytest.raises(RwError) as exc:
        check.check(ctx, [])
    assert exc.value.code == "not_found"
    assert not (exc.value.details or {}).get("status")
    assert len(ctx.urls) == 1


# --- query ----------------------------------------------------------------------------------


def test_instant_query_bounds_series():
    result = [{"metric": {"job": str(i)}, "value": [NOW_S, str(i)]} for i in range(5)]
    out = query.instant(Ctx([(200, ok({"resultType": "vector", "result": result}))]), "up", "", 3)
    assert out["total"] == 5 and out["omitted"] == 2 and len(out["series"]) == 3
    assert out["series"][1] == {"labels": {"job": "1"}, "value": 1.0}


def test_range_query_steps_and_summary():
    ctx = Ctx([(200, ok({"resultType": "matrix", "result": [
        {"metric": {"a": "b"}, "values": [[NOW_S - 60, "1"], [NOW_S - 30, "NaN"], [NOW_S, "3"]]}]}))])
    out = query.range_query(ctx, "x", "1h", "", "", 50, 120)
    assert "step=30s" in ctx.urls[0]
    assert out["series"][0]["summary"] == {"count": 2, "first": 1.0, "last": 3.0, "min": 1.0, "max": 3.0, "avg": 2.0}
    with pytest.raises(RwError):
        query.range_query(Ctx([]), "x", "now", "1h", "", 50, 120)


def test_auto_step_is_nice():
    assert query.auto_step(0, 3600, 120) == 30
    assert query.auto_step(0, 86400 * 7, 120) == 7200


def test_list_metrics_joins_metadata_and_filters():
    ctx = Ctx([(200, ok(["DCGM_FI_DEV_XID_ERROR", "up", "x_bucket"])),
               (200, ok({"DCGM_FI_DEV_XID_ERROR": [{"type": "gauge", "help": "xid", "unit": ""}],
                         "x": [{"type": "histogram", "help": "h", "unit": ""}]}))])
    out = query.list_metrics(ctx, "dcgm|bucket", "", "1h", 10)
    assert [i["name"] for i in out["items"]] == ["DCGM_FI_DEV_XID_ERROR", "x_bucket"]
    assert out["items"][1]["type"] == "histogram"


# --- rules, targets -------------------------------------------------------------------------


def test_list_alerts_orders_firing_first_and_counts():
    alerts = [{"labels": {"alertname": "A", "severity": "warning"}, "annotations": {"summary": "s"},
               "state": "pending", "activeAt": "2026-12-14T23:20:00Z", "value": "1e+00"},
              {"labels": {"alertname": "B"}, "annotations": {}, "state": "firing",
               "activeAt": "2026-12-14T23:00:00Z", "value": "79"}]
    out = rules.list_alerts(Ctx([(200, ok({"alerts": alerts}))]), "", "", 10)
    assert [a["alertname"] for a in out["items"]] == ["B", "A"]
    assert out["byState"] == {"pending": 1, "firing": 1} and out["items"][1]["summary"] == "s"


def test_list_rules_problems_first():
    groups = [{"name": "g", "file": "f", "interval": 30, "lastEvaluation": "2026-12-14T23:29:50Z",
               "evaluationTime": 0.001, "rules": [
                   {"type": "alerting", "name": "Ok", "health": "ok", "state": "inactive", "query": "x", "duration": 0},
                   {"type": "alerting", "name": "Bad", "health": "err", "lastError": "boom", "state": "inactive",
                    "query": "y", "duration": 300},
                   {"type": "recording", "name": "r:x", "health": "ok", "query": "z"}]}]
    out = rules.list_rules(Ctx([(200, ok({"groups": groups}))]), "", "", False, 10)
    assert out["rules"][0]["name"] == "Bad" and out["groups"][0]["unhealthy"] == 1
    out = rules.list_rules(Ctx([(200, ok({"groups": groups}))]), "", "", True, 10)
    assert [r["name"] for r in out["rules"]] == ["Bad"]


def test_list_targets_summarizes_jobs():
    active = [{"labels": {"job": "a", "instance": "1"}, "health": "up", "scrapePool": "p", "lastScrapeDuration": 0.2},
              {"labels": {"job": "a", "instance": "2"}, "health": "down", "lastError": "refused", "scrapePool": "p"}]
    out = targets.list_targets(Ctx([(200, ok({"activeTargets": active, "droppedTargetCounts": {"p": 3}}))]), "", "", 10)
    assert out["jobs"][0]["down"] == 1 and out["items"][0]["health"] == "down" and out["droppedTargets"] == 3


# --- explore --------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["query", "/api/v1/series", "label/__name__/values", "status/tsdb", "targets/metadata"])
def test_explore_allows_reads(path):
    assert explore.normalize(path)


@pytest.mark.parametrize("path", ["admin/tsdb/snapshot", "admin/tsdb/delete_series", "write", "otlp/v1/metrics",
                                  "read", "../federate", "status/../admin", "query?query=up", "label/a b/values"])
def test_explore_denies_everything_else(path):
    with pytest.raises(RwError) as exc:
        explore.normalize(path)
    assert exc.value.code == "invalid_input"


def test_explore_bound_cuts_result():
    data = {"resultType": "vector", "result": [{"metric": {"i": str(i)}, "value": [0, "1"]} for i in range(500)]}
    out, omitted = explore.bound(data, 2000)
    assert omitted["result"] > 0 and len(out["result"]) < 500


# --- signals and discovery ------------------------------------------------------------------


def test_signals_judge_share_and_thresholds():
    series = [{"labels": {"t": "1"}, "value": 720.0}, {"labels": {"t": "3"}, "value": 2.0}]
    signals.judge("share<", 0.1, series)
    assert [s["breach"] for s in series] == [False, True]
    assert signals.thresholds({"tmm_cpu_percent": 90})["tmmCpuPercent"] == 90.0
    with pytest.raises(RwError):
        signals.selected("nope")


def test_discovery_names_and_counts():
    assert discovery.resource_name("node-exporter") == "node-exporter"
    assert discovery.resource_name("serviceMonitor/a/b/0") == "serviceMonitor%2Fa%2Fb%2F0"
    resource = {"type": "prometheus/connection", "path": "prometheus/connections/c"}
    ctx = Ctx([(200, ok({"resultType": "vector", "result": [{"metric": {"job": "a"}, "value": [0, "3"]}]})),
               (200, ok({"resultType": "vector", "result": [{"metric": {"job": "a"}, "value": [0, "2"]}]}))],
              resource=resource)
    outputs, sync = discovery.discover(ctx, 100)
    assert outputs["jobs"]["items"] == [{"job": "a", "targets": 3, "up": 2, "down": 1}]
    assert sync["commit"]["partitions"][0]["status"] == "complete"


# --- auth scripts ---------------------------------------------------------------------------


def _env(tmp_path, keys=None, url="https://prom.example.com", context=""):
    ref = tmp_path / "ref"
    ref.mkdir()
    for key, value in (keys or {}).items():
        (ref / key).write_text(value + "\n")
    return {"RW_AUTH_REF_DIR": str(ref), "RW_AUTH_INPUT_SERVER_URL": url, "RW_AUTH_INPUT_CONTEXT_PATH": context,
            "RW_AUTH_OUT_ENV": str(tmp_path / "env"), "RW_AUTH_OUT_ERROR": str(tmp_path / "err")}


def test_basic_builds_header_and_joins_context(tmp_path):
    env = _env(tmp_path, {"username": "runwhen-ro", "password": "p:a ss"}, context="/prometheus/")
    assert basic.main(env) == 0
    lines = (tmp_path / "env").read_text().splitlines()
    assert lines[0] == "PROMETHEUS_URL=https://prom.example.com/prometheus"
    assert lines[1] == "PROMETHEUS_AUTH_HEADER=Authorization: Basic cnVud2hlbi1ybzpwOmEgc3M="


@pytest.mark.parametrize("keys, named", [
    ({"username": "run:when", "password": "justapassword"}, "username"),
    ({"username": "runwhen"}, "password"),
    ({"credentials": "runwhen:justapassword"}, "username"),
])
def test_basic_refuses_a_bad_or_missing_key(tmp_path, keys, named):
    env = _env(tmp_path, keys)
    assert basic.main(env) == 1
    err = json.loads((tmp_path / "err").read_text())
    assert err["code"] == "invalid_input" and named in err["message"] and "justapassword" not in err["message"]


def test_bearer_and_none(tmp_path):
    env = _env(tmp_path, {"bearerToken": "Bearer abc.def"})
    assert bearer.main(env) == 0
    assert (tmp_path / "env").read_text().splitlines()[1] == "PROMETHEUS_AUTH_HEADER=Authorization: Bearer abc.def"
    other = tmp_path / "n"
    other.mkdir()
    env = _env(other, url="http://prometheus-operated.monitoring:9090")
    assert none.main(env) == 0
    assert (other / "env").read_text().splitlines()[1] == "PROMETHEUS_AUTH_HEADER=Authorization:"


@pytest.mark.parametrize("url", ["https://prom.example.com/prometheus", "prom.example.com", "ftp://x"])
def test_auth_refuses_bad_url(tmp_path, url):
    env = _env(tmp_path, {"bearerToken": "t"}, url=url)
    assert bearer.main(env) == 1
